using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32.SafeHandles;

internal sealed class Engine : IDisposable
{
    private const uint KillOnClose = 0x2000;
    private const uint SuspendedWithoutConsole = 0x08000004;
    private const int UseStandardHandles = 0x100;
    private IntPtr job;
    private IntPtr process;
    private StreamWriter input;
    private StreamReader output, diagnostics;
    private readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 1024 * 1024 };
    internal readonly ConcurrentQueue<Dictionary<string, object>> Messages =
        new ConcurrentQueue<Dictionary<string, object>>();
    internal volatile bool Exited;
    internal uint ProcessId { get; private set; }

    [StructLayout(LayoutKind.Sequential)]
    private struct Security
    {
        public int Length; public IntPtr Descriptor;
        [MarshalAs(UnmanagedType.Bool)] public bool Inherit;
    }
    [StructLayout(LayoutKind.Sequential)]
    private struct Startup
    {
        public int Size;
        public IntPtr Reserved, Desktop, Title;
        public int X, Y, Width, Height, XChars, YChars, Fill, Flags;
        public short Show, ReservedSize;
        public IntPtr ReservedPointer, Input, Output, Error;
    }
    [StructLayout(LayoutKind.Sequential)]
    private struct ProcessInfo
    {
        public IntPtr Process, Thread;
        public uint ProcessId, ThreadId;
    }
    [StructLayout(LayoutKind.Sequential)]
    private struct Basic
    {
        public long ProcessTime, JobTime;
        public uint Flags;
        public UIntPtr MinWorking, MaxWorking;
        public uint ActiveProcesses;
        public UIntPtr Affinity;
        public uint Priority, Schedule;
    }
    [StructLayout(LayoutKind.Sequential)]
    private struct Limits
    {
        public Basic Basic;
        public ulong ReadOps, WriteOps, OtherOps, ReadBytes, WriteBytes, OtherBytes;
        public UIntPtr ProcessMemory, JobMemory, PeakProcessMemory, PeakJobMemory;
    }

    [DllImport("kernel32", SetLastError=true, CharSet=CharSet.Unicode)]
    private static extern IntPtr CreateJobObject(IntPtr security, string name);
    [DllImport("kernel32", SetLastError=true)]
    private static extern bool SetInformationJobObject(IntPtr job, int kind, ref Limits limits, int size);
    [DllImport("kernel32", SetLastError=true)]
    private static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [DllImport("kernel32", SetLastError=true)]
    private static extern bool CreatePipe(out IntPtr read, out IntPtr write, ref Security security, int size);
    [DllImport("kernel32", SetLastError=true)]
    private static extern bool SetHandleInformation(IntPtr handle, uint mask, uint flags);
    [DllImport("kernel32", SetLastError=true, CharSet=CharSet.Unicode)]
    private static extern bool CreateProcess(string executable, StringBuilder command, IntPtr processSecurity,
        IntPtr threadSecurity, bool inheritHandles, uint flags, IntPtr environment, string cwd,
        ref Startup startup, out ProcessInfo info);
    [DllImport("kernel32", SetLastError=true)]
    private static extern uint ResumeThread(IntPtr thread);
    [DllImport("kernel32")] private static extern bool TerminateProcess(IntPtr process, uint exit);
    [DllImport("kernel32")] private static extern bool CloseHandle(IntPtr handle);

    private static void Check(bool condition)
    {
        if (!condition) throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
    }

    private static void Close(ref IntPtr handle)
    {
        if (handle != IntPtr.Zero) { CloseHandle(handle); handle = IntPtr.Zero; }
    }

    private static FileStream Stream(ref IntPtr handle, FileAccess access)
    {
        var owned = new SafeFileHandle(handle, true);
        handle = IntPtr.Zero;
        return new FileStream(owned, access);
    }

    internal Engine(string path, string workspace)
    {
        var proc = Process.GetCurrentProcess();
        double identity = (proc.StartTime.ToUniversalTime() -
            new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds;
        string name = "Local\\PIPE-" + Guid.NewGuid().ToString("N");
        string command = String.Format(CultureInfo.InvariantCulture,
            "\"{0}\" serve --owner-pid {1} --owner-created {2:R} --owner-job {3} --heartbeat",
            path, proc.Id, identity, name);
        if (workspace != null) command += " --workspace \"" + workspace.TrimEnd('\\') + "\"";

        IntPtr readIn = IntPtr.Zero, writeIn = IntPtr.Zero, readOut = IntPtr.Zero, writeOut = IntPtr.Zero;
        IntPtr readErr = IntPtr.Zero, writeErr = IntPtr.Zero, thread = IntPtr.Zero;
        try
        {
            job = CreateJobObject(IntPtr.Zero, name);
            Check(job != IntPtr.Zero);
            var limits = new Limits();
            limits.Basic.Flags = KillOnClose;
            Check(SetInformationJobObject(job, 9, ref limits, Marshal.SizeOf(typeof(Limits))));
            var security = new Security { Length = Marshal.SizeOf(typeof(Security)), Inherit = true };
            Check(CreatePipe(out readIn, out writeIn, ref security, 0));
            Check(CreatePipe(out readOut, out writeOut, ref security, 0));
            Check(CreatePipe(out readErr, out writeErr, ref security, 0));
            Check(SetHandleInformation(writeIn, 1, 0));
            Check(SetHandleInformation(readOut, 1, 0));
            Check(SetHandleInformation(readErr, 1, 0));
            var startup = new Startup { Size = Marshal.SizeOf(typeof(Startup)), Flags = UseStandardHandles,
                                        Input = readIn, Output = writeOut, Error = writeErr };
            ProcessInfo info;
            Check(CreateProcess(path, new StringBuilder(command), IntPtr.Zero, IntPtr.Zero, true,
                                SuspendedWithoutConsole, IntPtr.Zero, Path.GetDirectoryName(path),
                                ref startup, out info));
            process = info.Process;
            thread = info.Thread;
            ProcessId = info.ProcessId;
            Check(AssignProcessToJobObject(job, process));
            Check(ResumeThread(thread) != UInt32.MaxValue);
            var utf8 = new UTF8Encoding(false);
            input = new StreamWriter(Stream(ref writeIn, FileAccess.Write), utf8) { AutoFlush = true };
            output = new StreamReader(Stream(ref readOut, FileAccess.Read), utf8);
            diagnostics = new StreamReader(Stream(ref readErr, FileAccess.Read), utf8);
            Task.Run((Action)Read);
            Task.Run(() => diagnostics.ReadToEnd());
        }
        catch
        {
            if (process != IntPtr.Zero) TerminateProcess(process, 1);
            Dispose();
            throw;
        }
        finally
        {
            Close(ref readIn); Close(ref writeIn); Close(ref readOut); Close(ref writeOut);
            Close(ref readErr); Close(ref writeErr); Close(ref thread);
        }
    }

    private void Read()
    {
        try
        {
            string line;
            while ((line = output.ReadLine()) != null)
                Messages.Enqueue(json.Deserialize<Dictionary<string, object>>(line));
        }
        catch (Exception error)
        {
            Messages.Enqueue(new Dictionary<string, object> { { "event", "client.error" }, { "data", error.Message } });
        }
        finally { Exited = true; }
    }

    internal string Send(string command, object parameters = null, string session = null, object version = null)
    {
        string id = Guid.NewGuid().ToString("N");
        var message = new Dictionary<string, object> {
            { "protocolVersion", "1.1" }, { "requestId", id }, { "command", command },
            { "parameters", parameters ?? new object() }
        };
        if (session != null) message["sessionId"] = session;
        if (version != null) message["baseVersion"] = version;
        input.WriteLine(json.Serialize(message));
        return id;
    }

    internal void Force() { Close(ref job); }

    public void Dispose()
    {
        Force();
        if (input != null) input.Dispose();
        if (output != null) output.Dispose();
        if (diagnostics != null) diagnostics.Dispose();
        Close(ref process);
    }
}

internal sealed class Editor : Form
{
    private readonly Engine engine;
    private readonly PictureBox preview = new PictureBox { Dock = DockStyle.Fill, SizeMode = PictureBoxSizeMode.Zoom };
    private readonly Label status = new Label { Text = "正在启动引擎", Dock = DockStyle.Bottom, Height = 28 };
    private readonly Dictionary<string, string> requests = new Dictionary<string, string>();
    private readonly Timer poll = new Timer { Interval = 35 };
    private readonly Timer heartbeat = new Timer { Interval = 2000 };
    private string session, currentTask;
    private object version;
    private List<object> history = new List<object>();
    private List<object> pendingHistory;
    private int historyIndex, pendingHistoryIndex;
    private bool ready, closing, dirty, smoke;
    private int exitCode = 1;
    private readonly Stopwatch shutdown = new Stopwatch();
    private readonly Stopwatch startup = Stopwatch.StartNew();

    internal Editor(string executable, string workspace, bool smoke)
    {
        this.smoke = smoke;
        Text = "PIPE 图像引擎";
        ClientSize = new Size(920, 650);
        var bar = new FlowLayoutPanel { Dock = DockStyle.Top, Height = 72, Padding = new Padding(8), AutoScroll = true };
        Controls.Add(preview); Controls.Add(bar); Controls.Add(status);
        Button(bar, "打开", Open);
        Button(bar, "另存为", Save);
        Button(bar, "锐化", () => Send("edit.run", new { operation = "sharpen" }, true));
        Button(bar, "撤销", () => MoveHistory(-1));
        Button(bar, "重做", () => MoveHistory(1));
        Button(bar, "恢复", () => Send("session.list"));
        Button(bar, "资源", () => Send("hardware.info"));
        Button(bar, "取消", () => Interrupt("task.cancel"));
        Button(bar, "强制终止任务", () => Interrupt("task.terminate"));
        Button(bar, "强制关闭引擎", () => Stop(true));
        engine = new Engine(executable, workspace);
        if (smoke) { Opacity = 0; ShowInTaskbar = false; }
        poll.Tick += (sender, args) => Read();
        heartbeat.Tick += (sender, args) => {
            if (ready && !closing && !engine.Exited) Send("engine.heartbeat");
        };
        poll.Start(); heartbeat.Start();
        FormClosing += (sender, args) => {
            if (engine.Exited) return;
            args.Cancel = true;
            if (!closing && (!dirty || MessageBox.Show("放弃未保存编辑并退出？", "PIPE",
                    MessageBoxButtons.YesNo) == DialogResult.Yes)) Stop(false);
        };
        FormClosed += (sender, args) => engine.Dispose();
    }

    internal int ExitCode { get { return exitCode; } }
    internal uint EnginePid { get { return engine.ProcessId; } }

    private static void Button(Control bar, string text, Action action)
    {
        var button = new Button { Text = text, AutoSize = true };
        button.Click += (sender, args) => action();
        bar.Controls.Add(button);
    }

    private static object Find(Dictionary<string, object> row, string key)
    {
        object value;
        return row.TryGetValue(key, out value) ? value : null;
    }

    private bool ImageBusy()
    {
        return currentTask != null || pendingHistory != null || requests.ContainsValue("image.open") ||
               requests.ContainsValue("image.save_as") || requests.ContainsValue("edit.run") ||
               requests.ContainsValue("image.preview") || requests.ContainsValue("session.recover");
    }

    private void Send(string command, object parameters = null, bool editing = false)
    {
        if (!ready || engine.Exited || (editing && (session == null || ImageBusy()))) return;
        try
        {
            string id = engine.Send(command, parameters, editing ? session : null, editing ? version : null);
            requests[id] = command;
        }
        catch (IOException error) { status.Text = error.Message; }
    }

    private void MoveHistory(int direction)
    {
        int target = historyIndex + direction;
        if (session == null || ImageBusy() || target < 0 || target >= history.Count)
            return;
        Retain(history, target);
    }

    private void Retain(List<object> retained, int selected)
    {
        string request = engine.Send("image.retain", new { retainVersions = retained }, session, retained[selected]);
        requests[request] = "image.retain";
        pendingHistory = retained;
        pendingHistoryIndex = selected;
    }

    private void Open()
    {
        if (ImageBusy()) return;
        if (dirty && MessageBox.Show("放弃当前未保存编辑并打开新图片？", "PIPE",
                                    MessageBoxButtons.YesNo) != DialogResult.Yes) return;
        using (var dialog = new OpenFileDialog())
            if (dialog.ShowDialog() == DialogResult.OK)
            {
                Send("image.open", new { input = dialog.FileName });
            }
    }

    private void Save()
    {
        if (session == null || ImageBusy()) return;
        using (var dialog = new SaveFileDialog { Filter = "PNG (*.png)|*.png|TIFF (*.tif)|*.tif|JPEG (*.jpg)|*.jpg" })
            if (dialog.ShowDialog() == DialogResult.OK)
                Send("image.save_as", new { output = dialog.FileName, overwrite = File.Exists(dialog.FileName) }, true);
    }

    private void Interrupt(string command)
    {
        if (currentTask != null) Send(command, new { taskId = currentTask });
    }

    private void Stop(bool force)
    {
        closing = true;
        status.Text = "正在关闭引擎";
        if (force) engine.Force();
        else { Send("engine.shutdown"); shutdown.Restart(); }
    }

    private void ShowPreview(string path)
    {
        using (var image = Image.FromFile(path))
        {
            var old = preview.Image;
            preview.Image = new Bitmap(image);
            if (old != null) old.Dispose();
        }
    }

    private void Result(string command, Dictionary<string, object> data)
    {
        if (data == null) return;
        if (command == "image.preview") { ShowPreview((string)data["path"]); return; }
        if (command == "hardware.info")
        {
            var memory = Find(data, "memory") as Dictionary<string, object>;
            if (memory != null) status.Text = String.Format("可用内存 {0:F2} GiB",
                Convert.ToDouble(memory["availableBytes"]) / 1073741824);
            return;
        }
        if (command == "session.list")
        {
            if (ImageBusy()) return;
            var candidates = Find(data, "recoveries") as System.Collections.IList;
            if (candidates == null || candidates.Count == 0) { status.Text = "没有待恢复会话"; return; }
            var item = (Dictionary<string, object>)candidates[0];
            if (MessageBox.Show("恢复 " + item["path"] + "？", "PIPE", MessageBoxButtons.YesNo) == DialogResult.Yes)
                Send("session.recover", new { recoveryId = item["recoveryId"] });
            return;
        }
        if (!data.ContainsKey("version")) return;
        if (command == "edit.run")
        {
            var retained = history.GetRange(0, historyIndex + 1);
            retained.Add(data["version"]);
            if (retained.Count > 16) retained.RemoveAt(0);
            Retain(retained, retained.Count - 1);
            return;
        }
        string previous = session;
        session = (string)(Find(data, "sessionId") ?? session);
        version = data["version"];
        if (previous != session)
        {
            if (previous != null) engine.Send("image.close", session: previous);
            history = new List<object> { version };
            historyIndex = 0;
        }
        if (command == "image.retain" && pendingHistory != null)
        {
            history = pendingHistory;
            historyIndex = pendingHistoryIndex;
            pendingHistory = null;
        }
        dirty = (bool)(Find(data, "dirty") ?? false);
        var image = Find(data, "preview") as Dictionary<string, object>;
        if (image != null) ShowPreview((string)image["path"]);
        else if (command != "image.save_as") Send("image.preview", null, true);
    }

    private void Read()
    {
        Dictionary<string, object> row;
        while (engine.Messages.TryDequeue(out row))
        {
            string name = (string)Find(row, "event");
            string id = (string)Find(row, "requestId");
            string command = null;
            if (id != null) requests.TryGetValue(id, out command);
            var data = Find(row, "data") as Dictionary<string, object>;
            try
            {
                if (name == "engine.ready")
                {
                    ready = data != null && (bool)data["managed"];
                    status.Text = ready ? "就绪" : "托管模式启动失败";
                    if (smoke) Stop(false);
                }
                else if (name == "engine.shutdown" && ready) exitCode = 0;
                else if (name == "client.error") status.Text = Convert.ToString(Find(row, "data"));
                else if (name == "task.phase" && data != null) status.Text = Convert.ToString(data["message"]);
                else if (name == "task.completed" || name == "task.cancelled" || name == "task.failed")
                {
                    currentTask = null;
                    if (id != null) requests.Remove(id);
                    if (name == "task.completed") { status.Text = "已完成"; Result(command, data); }
                    else status.Text = (string)((Dictionary<string, object>)data["error"])["message"];
                }
                else if (row.ContainsKey("ok") && id != null)
                {
                    bool ok = (bool)row["ok"];
                    if (!ok)
                    {
                        if (command == "image.retain") pendingHistory = null;
                        status.Text = (string)((Dictionary<string, object>)row["error"])["message"];
                    }
                    var result = Find(row, "result") as Dictionary<string, object>;
                    if (ok && result != null && result.ContainsKey("taskId") &&
                        command != "task.cancel" && command != "task.terminate")
                        currentTask = (string)result["taskId"];
                    else
                    {
                        requests.Remove(id);
                        if (ok) Result(command, result);
                    }
                }
            }
            catch (Exception error) { status.Text = error.Message; }
        }
        if (shutdown.IsRunning && shutdown.ElapsedMilliseconds > 10000) engine.Force();
        if (smoke && !ready && startup.ElapsedMilliseconds > 10000) engine.Force();
        if (engine.Exited)
        {
            if (closing || smoke) Close();
            else status.Text = "引擎已退出，可关闭窗口";
        }
    }
}

internal static class Program
{
    [STAThread]
    private static int Main(string[] args)
    {
        string engine = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "PIPE.exe");
        bool smoke = args.Length > 0 && args[0] == "--smoke";
        string workspace = smoke && args.Length > 1 ? Path.GetFullPath(args[1]) : null;
        try
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            using (var editor = new Editor(engine, workspace, smoke))
            {
                Application.Run(editor);
                return editor.ExitCode;
            }
        }
        catch (Exception error)
        {
            if (!smoke) MessageBox.Show(error.Message, "PIPE");
            else Console.Error.WriteLine(error);
            return 1;
        }
    }
}

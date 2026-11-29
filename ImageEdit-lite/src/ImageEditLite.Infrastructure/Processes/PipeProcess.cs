using System.Collections;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;

namespace ImageEditLite.Infrastructure.Processes;

internal sealed class PipeProcess : IDisposable
{
    private readonly SafeFileHandle job;
    private readonly Process process;
    public StreamWriter Input { get; }
    public StreamReader Output { get; }
    public StreamReader Diagnostics { get; }

    private PipeProcess(SafeFileHandle job, Process process, SafeFileHandle input,
        SafeFileHandle output, SafeFileHandle diagnostics)
    {
        this.job = job;
        this.process = process;
        var utf8 = new UTF8Encoding(false, true);
        Input = new(new FileStream(input, FileAccess.Write), utf8) { NewLine = "\n" };
        Output = new(new FileStream(output, FileAccess.Read), utf8);
        Diagnostics = new(new FileStream(diagnostics, FileAccess.Read), Encoding.UTF8);
    }

    public static PipeProcess Start(string executable, string workspace, string config, string data)
    {
        using var owner = Process.GetCurrentProcess();
        var identity = (owner.StartTime.ToUniversalTime() - DateTime.UnixEpoch).TotalSeconds;
        var name = @"Local\ImageEditLite-" + Guid.NewGuid().ToString("N");
        var command = new StringBuilder(FormattableString.Invariant(
            $"\"{executable}\" serve --transport stdio --config \"{config}\" --workspace \"{workspace}\" --offline true --owner-pid {owner.Id} --owner-created {identity:R} --owner-job {name} --heartbeat"));

        var environment = new SortedDictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        foreach (DictionaryEntry pair in Environment.GetEnvironmentVariables())
            environment[(string)pair.Key] = (string)pair.Value!;
        foreach (var (variable, relative) in new Dictionary<string, string>
        {
            ["TEMP"] = "temp", ["TMP"] = "temp", ["TMPDIR"] = "temp",
            ["HF_HOME"] = "cache/runtime/huggingface", ["HF_HUB_CACHE"] = "cache/runtime/huggingface/hub",
            ["TORCH_HOME"] = "cache/runtime/torch", ["XDG_CACHE_HOME"] = "cache/runtime/xdg",
            ["CUDA_CACHE_PATH"] = "cache/runtime/cuda", ["PYTHONPYCACHEPREFIX"] = "cache/runtime/python"
        })
        {
            environment[variable] = Directory.CreateDirectory(Path.Combine(data, relative)).FullName;
        }
        environment["HF_HUB_OFFLINE"] = "1";
        environment["TRANSFORMERS_OFFLINE"] = "1";
        environment["PYTHONDONTWRITEBYTECODE"] = "1";
        var block = Marshal.StringToHGlobalUni(string.Join('\0', environment.Select(p => $"{p.Key}={p.Value}")) + "\0");

        var job = CreateJobObject(IntPtr.Zero, name);
        SafeFileHandle? inRead = null, inWrite = null, outRead = null, outWrite = null,
            errRead = null, errWrite = null;
        IntPtr attributes = IntPtr.Zero, handles = IntPtr.Zero;
        bool initialized = false, transferred = false;
        try
        {
            Check(!job.IsInvalid);
            var limits = new Limits();
            limits.Basic.Flags = 0x2000;
            Check(SetInformationJobObject(job, 9, ref limits, Marshal.SizeOf<Limits>()));
            var security = new Security { Length = Marshal.SizeOf<Security>(), Inherit = true };
            Check(CreatePipe(out inRead, out inWrite, ref security, 0));
            Check(CreatePipe(out outRead, out outWrite, ref security, 0));
            Check(CreatePipe(out errRead, out errWrite, ref security, 0));
            Check(SetHandleInformation(inWrite, 1, 0));
            Check(SetHandleInformation(outRead, 1, 0));
            Check(SetHandleInformation(errRead, 1, 0));

            nuint size = 0;
            InitializeProcThreadAttributeList(IntPtr.Zero, 1, 0, ref size);
            attributes = Marshal.AllocHGlobal(checked((int)size));
            Check(InitializeProcThreadAttributeList(attributes, 1, 0, ref size));
            initialized = true;
            var inherited = new[] { inRead.DangerousGetHandle(), outWrite.DangerousGetHandle(), errWrite.DangerousGetHandle() };
            handles = Marshal.AllocHGlobal(IntPtr.Size * inherited.Length);
            Marshal.Copy(inherited, 0, handles, inherited.Length);
            Check(UpdateProcThreadAttribute(attributes, 0, 0x20002, handles,
                (nuint)(IntPtr.Size * inherited.Length), IntPtr.Zero, IntPtr.Zero));
            var startup = new StartupEx
            {
                Startup = new Startup
                {
                    Size = Marshal.SizeOf<StartupEx>(), Flags = 0x100,
                    Input = inherited[0], Output = inherited[1], Error = inherited[2]
                },
                Attributes = attributes
            };
            const uint suspendedWithUnicodeEnvironmentAndNoConsole = 0x08080404;
            Check(CreateProcess(executable, command, IntPtr.Zero, IntPtr.Zero, true,
                suspendedWithUnicodeEnvironmentAndNoConsole, block, Path.GetDirectoryName(executable)!,
                ref startup, out var info));
            using var nativeProcess = new SafeFileHandle(info.Process, true);
            using var thread = new SafeFileHandle(info.Thread, true);
            Process? process = null;
            try
            {
                Check(AssignProcessToJobObject(job, nativeProcess));
                process = Process.GetProcessById(checked((int)info.ProcessId));
                Check(ResumeThread(thread) != uint.MaxValue);
                var result = new PipeProcess(job, process, inWrite, outRead, errRead);
                transferred = true;
                return result;
            }
            catch
            {
                TerminateProcess(nativeProcess, 1);
                process?.Dispose();
                throw;
            }
        }
        finally
        {
            if (initialized) DeleteProcThreadAttributeList(attributes);
            Marshal.FreeHGlobal(attributes);
            Marshal.FreeHGlobal(handles);
            Marshal.FreeHGlobal(block);
            inRead?.Dispose();
            outWrite?.Dispose();
            errWrite?.Dispose();
            if (!transferred)
            {
                inWrite?.Dispose();
                outRead?.Dispose();
                errRead?.Dispose();
                job.Dispose();
            }
        }
    }

    public Task WaitAsync(CancellationToken cancellationToken) => process.WaitForExitAsync(cancellationToken);
    public void KillTree() => job.Dispose();

    public void Dispose()
    {
        KillTree();
        Input.Dispose();
        Output.Dispose();
        Diagnostics.Dispose();
        process.Dispose();
    }

    private static void Check(bool condition)
    {
        if (!condition) throw new Win32Exception(Marshal.GetLastWin32Error());
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct Security
    {
        public int Length;
        public IntPtr Descriptor;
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
    private struct StartupEx
    {
        public Startup Startup;
        public IntPtr Attributes;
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
        public nuint MinWorking, MaxWorking;
        public uint ActiveProcesses;
        public nuint Affinity;
        public uint Priority, Schedule;
    }
    [StructLayout(LayoutKind.Sequential)]
    private struct Limits
    {
        public Basic Basic;
        public ulong ReadOps, WriteOps, OtherOps, ReadBytes, WriteBytes, OtherBytes;
        public nuint ProcessMemory, JobMemory, PeakProcessMemory, PeakJobMemory;
    }

    [DllImport("kernel32", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern SafeFileHandle CreateJobObject(IntPtr security, string name);
    [DllImport("kernel32", SetLastError = true)]
    private static extern bool SetInformationJobObject(SafeFileHandle job, int kind, ref Limits limits, int size);
    [DllImport("kernel32", SetLastError = true)]
    private static extern bool AssignProcessToJobObject(SafeFileHandle job, SafeFileHandle process);
    [DllImport("kernel32", SetLastError = true)]
    private static extern bool CreatePipe(out SafeFileHandle read, out SafeFileHandle write, ref Security security, int size);
    [DllImport("kernel32", SetLastError = true)]
    private static extern bool SetHandleInformation(SafeFileHandle handle, uint mask, uint flags);
    [DllImport("kernel32", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern bool CreateProcess(string executable, StringBuilder command, IntPtr processSecurity,
        IntPtr threadSecurity, bool inheritHandles, uint flags, IntPtr environment, string cwd,
        ref StartupEx startup, out ProcessInfo info);
    [DllImport("kernel32", SetLastError = true)]
    private static extern bool InitializeProcThreadAttributeList(IntPtr attributes, int count, int flags, ref nuint size);
    [DllImport("kernel32", SetLastError = true)]
    private static extern bool UpdateProcThreadAttribute(IntPtr attributes, uint flags, nuint attribute, IntPtr value,
        nuint size, IntPtr previous, IntPtr returnedSize);
    [DllImport("kernel32")]
    private static extern void DeleteProcThreadAttributeList(IntPtr attributes);
    [DllImport("kernel32", SetLastError = true)]
    private static extern uint ResumeThread(SafeFileHandle thread);
    [DllImport("kernel32")] private static extern bool TerminateProcess(SafeFileHandle process, uint exit);
}

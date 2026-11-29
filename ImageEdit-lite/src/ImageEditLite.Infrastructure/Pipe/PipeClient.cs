using System.Collections.Concurrent;
using System.Text;
using System.Text.Json;
using ImageEditLite.Core.Contracts;
using ImageEditLite.Infrastructure.Processes;
using ImageEditLite.Infrastructure.Storage;

namespace ImageEditLite.Infrastructure.Pipe;

public sealed class PipeException(string code, string message, bool retryable = false) : Exception(message)
{
    public string Code { get; } = code;
    public bool Retryable { get; } = retryable;

    internal static PipeException From(JsonElement error) =>
        new(error.Text("code") ?? "PIPE_ERROR", error.Text("message") ?? "PIPE 请求失败。",
            error.Flag("retryable"));
}

public sealed class PipeClient : IAsyncDisposable
{
    private sealed class Request
    {
        public TaskCompletionSource<JsonElement> Result { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);
        public Action<JsonElement>? OnUpdate { get; init; }
        public bool WaitForTerminal { get; init; }
    }

    private const int MaxMessage = 4 * 1024 * 1024;
    private readonly ConcurrentDictionary<string, Request> requests = new();
    private readonly SemaphoreSlim sendGate = new(1);
    private readonly SemaphoreSlim businessGate = new(1);
    private readonly TaskCompletionSource<JsonElement> ready = new(TaskCreationOptions.RunContinuationsAsynchronously);
    private readonly CancellationTokenSource lifetime = new();
    private readonly PipeProcess process;
    private readonly Task reader, diagnostics, heartbeat;
    private readonly TaskCompletionSource closed = new(TaskCreationOptions.RunContinuationsAsynchronously);
    private int sequence, stopping;
    public event Action<JsonElement>? EventReceived;
    public bool IsConnected => !lifetime.IsCancellationRequested;
    public Task Closed => closed.Task;

    private PipeClient(PipeProcess process, string logFolder)
    {
        this.process = process;
        reader = Task.Run(ReadOutput);
        diagnostics = Task.Run(() => ReadDiagnostics(logFolder));
        heartbeat = Task.Run(HeartbeatAsync);
    }

    public static async Task<PipeClient> ConnectAsync(AppPaths paths)
    {
        if (!File.Exists(paths.Engine))
            throw new FileNotFoundException("找不到 PIPE 引擎。", paths.Engine);
        var process = await Task.Run(() => PipeProcess.Start(paths.Engine, paths.Workspace, paths.Config, paths.Data));
        var client = new PipeClient(process, paths.Logs);
        try
        {
            var hello = await client.ready.Task.WaitAsync(TimeSpan.FromSeconds(15));
            if (!hello.Flag("managed"))
                throw new InvalidDataException("PIPE 未确认托管启动。");
            return client;
        }
        catch
        {
            await client.DisposeAsync();
            throw;
        }
    }

    public async Task<JsonElement> RunAsync(string command, object? parameters = null, string? session = null,
        int? version = null, Action<JsonElement>? update = null)
    {
        await businessGate.WaitAsync(lifetime.Token);
        try { return await SendAsync(command, parameters, session, version, update); }
        finally { businessGate.Release(); }
    }

    public Task<JsonElement> ControlAsync(string command, object? parameters = null) =>
        SendAsync(command, parameters).WaitAsync(TimeSpan.FromSeconds(5));

    private async Task<JsonElement> SendAsync(string command, object? parameters = null, string? session = null,
        int? version = null, Action<JsonElement>? update = null)
    {
        lifetime.Token.ThrowIfCancellationRequested();
        string id = Interlocked.Increment(ref sequence).ToString(System.Globalization.CultureInfo.InvariantCulture);
        var message = new Dictionary<string, object>
        {
            ["protocolVersion"] = "1.1", ["requestId"] = id, ["command"] = command
        };
        if (parameters is not null) message["parameters"] = parameters;
        if (session is not null) message["sessionId"] = session;
        if (version.HasValue) message["baseVersion"] = version.Value;
        var request = new Request
        {
            OnUpdate = update,
            WaitForTerminal = command is "image.open" or "image.convert" or "image.preview" or "image.tile"
                or "image.save" or "image.save_as" or "edit.run" or "ai.run"
        };
        try
        {
            await sendGate.WaitAsync(lifetime.Token);
            try
            {
                lifetime.Token.ThrowIfCancellationRequested();
                requests[id] = request;
                await process.Input.WriteLineAsync(JsonSerializer.Serialize(message));
                await process.Input.FlushAsync();
            }
            finally { sendGate.Release(); }
            return await request.Result.Task.WaitAsync(lifetime.Token);
        }
        finally { requests.TryRemove(id, out _); }
    }

    private void ReadOutput()
    {
        Exception failure = new IOException("PIPE 连接已关闭。");
        try
        {
            // Read chunks so a malformed peer cannot allocate an unbounded line.
            var buffer = new char[8192];
            var line = new StringBuilder();
            int count;
            while ((count = process.Output.Read(buffer, 0, buffer.Length)) > 0)
            {
                for (int start = 0; start < count;)
                {
                    int end = Array.IndexOf(buffer, '\n', start, count - start);
                    int length = (end < 0 ? count : end) - start;
                    if (line.Length + length > MaxMessage)
                        throw new InvalidDataException("PIPE 消息超过大小上限。");
                    line.Append(buffer, start, length);
                    if (end < 0) break;
                    using var json = JsonDocument.Parse(line.ToString());
                    Dispatch(json.RootElement.Clone());
                    line.Clear();
                    start = end + 1;
                }
            }
            if (line.Length != 0) throw new InvalidDataException("PIPE 发送了不完整的消息。");
        }
        catch (Exception error) { failure = error; }
        finally
        {
            if (Volatile.Read(ref stopping) == 0) process.KillTree();
            ready.TrySetException(failure);
            foreach (var request in requests.Values)
                request.Result.TrySetException(failure);
            lifetime.Cancel();
            closed.TrySetResult();
        }
    }

    private void Dispatch(JsonElement message)
    {
        if (message.Text("protocolVersion") is not { } protocol || !protocol.StartsWith("1.", StringComparison.Ordinal))
            throw new InvalidDataException("不支持的 PIPE 协议版本。");
        var name = message.Text("event");
        var data = message.Field("data");
        if (name == "engine.ready") ready.TrySetResult(data);
        if (message.Text("requestId") is { } id && requests.TryGetValue(id, out var request))
        {
            if (name is null)
            {
                if (!message.Flag("ok")) request.Result.TrySetException(PipeException.From(message.Field("error")));
                else
                {
                    var result = message.Field("result");
                    if (!request.WaitForTerminal || result.Text("taskId") is null) request.Result.TrySetResult(result);
                    else request.OnUpdate?.Invoke(message);
                }
            }
            else if (name == "task.completed") request.Result.TrySetResult(data);
            else if (name is "task.failed" or "task.cancelled")
                request.Result.TrySetException(PipeException.From(data.Field("error")));
            else request.OnUpdate?.Invoke(message);
        }
        if (name is not null) EventReceived?.Invoke(message);
    }

    private void ReadDiagnostics(string folder)
    {
        // Keep draining stderr after the diagnostic limit.
        var buffer = new char[4096];
        StreamWriter? log = null;
        try
        {
            var file = Path.Combine(folder, $"pipe-{Environment.ProcessId}.log");
            log = new StreamWriter(file, append: false);
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException) { }
        using (log)
        {
            int count, remaining = 256 * 1024;
            try
            {
                while ((count = process.Diagnostics.Read(buffer, 0, buffer.Length)) > 0)
                {
                    if (log is null || remaining == 0) continue;
                    int written = Math.Min(count, remaining);
                    try { log.Write(buffer, 0, written); log.Flush(); }
                    catch (IOException) { remaining = 0; continue; }
                    remaining -= written;
                }
            }
            catch (IOException) { }
        }
    }

    private async Task HeartbeatAsync()
    {
        using var timer = new PeriodicTimer(TimeSpan.FromSeconds(2));
        try
        {
            await ready.Task.WaitAsync(lifetime.Token);
            while (await timer.WaitForNextTickAsync(lifetime.Token))
                await ControlAsync("engine.heartbeat");
        }
        catch (Exception) when (lifetime.IsCancellationRequested || Volatile.Read(ref stopping) != 0) { }
        catch (Exception) { process.KillTree(); }
    }

    public void ForceStop() => process.KillTree();

    public async ValueTask DisposeAsync()
    {
        if (Interlocked.Exchange(ref stopping, 1) != 0) return;
        if (IsConnected)
        {
            try
            {
                await ControlAsync("engine.shutdown");
                using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(12));
                await process.WaitAsync(timeout.Token);
            }
            catch (Exception) { process.KillTree(); }
        }
        process.KillTree();
        await Task.WhenAll(reader, diagnostics, heartbeat).ConfigureAwait(false);
        process.Dispose();
    }
}

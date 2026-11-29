using System.Text.Json;
using ImageEditLite.Core.Contracts;
using ImageEditLite.Core.Models;
using ImageEditLite.Infrastructure.Pipe;
using ImageEditLite.Infrastructure.Storage;

namespace ImageEditLite.IntegrationTests;

public sealed class PipeIntegrationTests : IAsyncLifetime
{
    private readonly string root = Path.Combine(Path.GetTempPath(), "ImageEditLiteTests-" + Guid.NewGuid().ToString("N"));
    private PipeClient client = null!;
    private AppPaths paths = null!;

    public async Task InitializeAsync()
    {
        string? engine = Environment.GetEnvironmentVariable("IMAGEEDITLITE_TEST_ENGINE");
        if (string.IsNullOrWhiteSpace(engine))
        {
            var folder = new DirectoryInfo(AppContext.BaseDirectory);
            while (folder is not null && !File.Exists(Path.Combine(folder.FullName, "ImageEditLite.sln")))
                folder = folder.Parent;
            engine = folder is null ? null : Path.Combine(folder.FullName, "..", "PIPE", "dist", "0.3.1", "PIPE", "PIPE.exe");
        }
        Assert.True(File.Exists(engine), "Set IMAGEEDITLITE_TEST_ENGINE to the built PIPE.exe.");
        paths = new AppPaths(root, engine);
        paths.Prepare();
        client = await PipeClient.ConnectAsync(paths);
    }

    [Fact(Timeout = 120000)]
    public async Task OpenTileEditUndoRedoAndSaveUseCommittedVersions()
    {
        var input = Path.Combine(root, "原 图.bmp");
        CreateBitmap(input);
        var opened = await client.RunAsync("image.open", new { input });
        var initial = ImageSession.From(opened);
        Assert.Equal(32, initial.Width);
        Assert.Equal(16, initial.Height);
        Assert.False(initial.Dirty);
        Assert.True(paths.OwnsDisplayFile(opened.Field("preview").Text("path")!));

        var tile = await client.RunAsync("image.tile", new { level = 0, col = 0, row = 0 }, initial.Id, initial.Version);
        Assert.Equal(initial.Version, tile.Integer("version"));
        Assert.Equal(32, tile.Integer("width"));
        Assert.True(paths.OwnsDisplayFile(tile.Text("path")!));

        var edited = ImageSession.From(await client.RunAsync("edit.run", new
        {
            operation = "color_balance",
            region = new { type = "rectangle", x = 0, y = 0, width = 8, height = 8 },
            parameters = new { red = 0.5 }
        }, initial.Id, initial.Version));
        Assert.True(edited.Dirty);
        var checkpoint = ImageSession.From(await client.RunAsync("image.info", session: initial.Id));
        Assert.Equal(initial.Version, checkpoint.Version);
        var stale = await Assert.ThrowsAsync<PipeException>(() =>
            client.RunAsync("image.retain", session: initial.Id, version: edited.Version + 1));
        Assert.Equal("STALE_VERSION", stale.Code);

        var retainVersions = new[] { initial.Version, edited.Version };
        var undone = ImageSession.From(await client.RunAsync("image.retain", new { retainVersions }, initial.Id, initial.Version));
        Assert.Equal(initial.Version, undone.Version);
        Assert.False(undone.Dirty);
        var redone = ImageSession.From(await client.RunAsync("image.retain", new { retainVersions }, edited.Id, edited.Version));
        Assert.Equal(edited.Version, redone.Version);

        var output = Path.Combine(root, "另 存.bmp");
        var saved = ImageSession.From(await client.RunAsync("image.save_as",
            new { output, overwrite = false }, redone.Id, redone.Version));
        Assert.Equal(output, saved.Path);
        Assert.Equal(redone.Version, saved.SavedVersion);
        Assert.False(saved.Dirty);
        Assert.Equal((100, 80, 60), ReadBmpPixel(output, 12, 0));
        Assert.Equal((50, 80, 60), ReadBmpPixel(output, 3, 0));
        await client.RunAsync("image.close", session: saved.Id);
    }

    [Fact(Timeout = 120000)]
    public async Task BundledModelCanBeSelectedByWeightFile()
    {
        string modelDirectory = Path.Combine(Path.GetDirectoryName(paths.Engine)!, "models", "flux2-klein-4b");
        string weight = Path.Combine(modelDirectory, "flux-2-klein-4b-Q4_0.gguf");
        var inspected = await client.RunAsync("model.inspect_file", new { input = weight });
        Assert.Equal("flux2-klein-4b", inspected.Text("existingId"));
        var operations = await client.RunAsync("ai.list");
        Assert.Contains(operations.Field("models").Field("custom").Items(),
            item => item.GetString() == "flux2-klein-4b");

        string encoder = Path.Combine(modelDirectory, "Qwen3-4B-Q4_K_M.gguf");
        var error = await Assert.ThrowsAsync<PipeException>(() =>
            client.RunAsync("model.inspect_file", new { input = encoder }));
        Assert.Equal("MODEL_INVALID", error.Code);
        string vae = Path.Combine(modelDirectory, "flux2-vae.safetensors");
        error = await Assert.ThrowsAsync<PipeException>(() => client.RunAsync("model.inspect_file", new { input = vae }));
        Assert.Equal("MODEL_INVALID", error.Code);
    }

    [Fact(Timeout = 120000)]
    public async Task OnnxModelIsDiscoveredAndCommitsOnlyInsideItsSelection()
    {
        var input = Path.Combine(root, "onnx-source.bmp");
        var output = Path.Combine(root, "onnx-result.bmp");
        var model = Path.Combine(root, "invert.onnx");
        var manifest = Path.Combine(root, "invert.json");
        // Tiny dynamic NCHW graph with one Sub node. Its result is 1 − X.
        byte[] graph =
        [
            8, 8, 58, 124, 10, 16, 18, 1, 89, 10, 3, 111, 110, 101, 10, 1, 88, 34, 3, 83, 117, 98, 18, 9, 84, 101, 115, 116, 71, 114, 97, 112,
            104, 42, 13, 16, 1, 66, 3, 111, 110, 101, 74, 4, 0, 0, 128, 63, 90, 38, 10, 1, 88, 18, 33, 10, 31, 8, 1, 18, 27, 10, 2, 8,
            1, 10, 2, 8, 3, 10, 8, 18, 6, 104, 101, 105, 103, 104, 116, 10, 7, 18, 5, 119, 105, 100, 116, 104, 98, 38, 10, 1, 89, 18, 33, 10,
            31, 8, 1, 18, 27, 10, 2, 8, 1, 10, 2, 8, 3, 10, 8, 18, 6, 104, 101, 105, 103, 104, 116, 10, 7, 18, 5, 119, 105, 100, 116, 104, 66, 2, 16, 11
        ];
        File.WriteAllBytes(model, graph);
        File.WriteAllText(manifest, """
            {"schemaVersion":"1.0","id":"tiny-restore","backend":"onnx","format":"onnx",
             "architecture":"rgb","files":{"model":"invert.onnx"}}
            """);
        CreateBitmap(input);

        var registered = await client.RunAsync("model.add", new { manifest });
        Assert.Equal("tiny-restore", registered.Text("id"));
        var operations = await client.RunAsync("ai.list");
        Assert.Contains(operations.Field("models").Field("restore").Items(), item => item.GetString() == "tiny-restore");
        var initial = ImageSession.From(await client.RunAsync("image.open", new { input }));
        var result = await client.RunAsync("ai.run", new
        {
            operation = "restore",
            modelId = "tiny-restore",
            composition = new { preserveOutside = true, contextPadding = 0, alignment = "none" },
            region = new { type = "rectangle", x = 0, y = 0, width = 8, height = 8 }
        }, initial.Id, initial.Version);
        var edited = ImageSession.From(result);
        Assert.True(edited.Dirty);
        Assert.Equal("onnx", result.Field("inference").Text("backend"));
        await client.RunAsync("image.save_as", new { output }, edited.Id, edited.Version);
        Assert.Equal((155, 175, 195), ReadBmpPixel(output, 3, 0));
        Assert.Equal((100, 80, 60), ReadBmpPixel(output, 12, 0));
        await client.RunAsync("model.remove", new { id = "tiny-restore" });
        Assert.True(File.Exists(model));
    }

    [Fact(Timeout = 120000)]
    public async Task ForceTerminationOnlyStopsTrackedWorker()
    {
        var ack = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
        var pending = client.RunAsync("ai.run", new { operation = "simulate", inference = new { unresponsive = true } },
            update: message =>
            {
                if (message.Field("result").Text("taskId") is { } id) ack.TrySetResult(id);
            });
        string id = await ack.Task.WaitAsync(TimeSpan.FromSeconds(20));
        var state = await client.ControlAsync("task.status", new { taskId = id });
        Assert.Equal(id, state.Text("taskId"));
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(10));
        while (true)
        {
            var engine = await client.ControlAsync("engine.processes");
            if (engine.Field("processes").Items().Any(item => item.Text("taskId") == id)) break;
            await Task.Delay(50, timeout.Token);
        }
        var response = await client.ControlAsync("task.terminate", new { taskId = id });
        Assert.True(response.Flag("accepted"));
        var cancelled = await Assert.ThrowsAsync<PipeException>(async () => await pending);
        Assert.Equal("CANCELLED", cancelled.Code);
        var remaining = await client.ControlAsync("engine.processes");
        Assert.DoesNotContain(remaining.Field("processes").Items(), item => item.Text("taskId") == id);
        Assert.Equal("ok", (await client.RunAsync("engine.health")).Text("status"));
    }

    [Fact(Timeout = 120000)]
    public async Task TelemetryReportsActualSystemAndProcessMemory()
    {
        var sample = new TaskCompletionSource<JsonElement>(TaskCreationOptions.RunContinuationsAsynchronously);
        client.EventReceived += message =>
        {
            if (message.Text("event") == "hardware.metrics") sample.TrySetResult(message.Field("data"));
        };
        await client.ControlAsync("telemetry.configure",
            new { mode = "always", intervalMs = 500, metrics = new[] { "memory", "process" } });
        var metrics = await sample.Task.WaitAsync(TimeSpan.FromSeconds(10));
        Assert.True(metrics.Field("memory").Field("totalBytes").GetInt64() > 0);
        Assert.True(metrics.Field("process").Field("rssBytes").GetInt64() > 0);
        await client.ControlAsync("telemetry.configure", new { mode = "off" });
    }

    [Fact(Timeout = 120000)]
    public async Task DirtySessionRecoversAfterEngineIsKilled()
    {
        string input = Path.Combine(root, "recovery.bmp");
        CreateBitmap(input);
        var opened = ImageSession.From(await client.RunAsync("image.open", new { input }));
        var candidate = ImageSession.From(await client.RunAsync("edit.run",
            new { operation = "contrast", parameters = new { factor = 1.2 } }, opened.Id, opened.Version));
        await client.RunAsync("image.retain", new { retainVersions = new[] { opened.Version } }, opened.Id, candidate.Version);
        client.ForceStop();
        await client.Closed.WaitAsync(TimeSpan.FromSeconds(15));
        await client.DisposeAsync();

        client = await PipeClient.ConnectAsync(paths);
        var recovery = Assert.Single((await client.RunAsync("session.list")).Field("recoveries").Items());
        var restored = ImageSession.From(await client.RunAsync("session.recover",
            new { recoveryId = recovery.Text("recoveryId") }));
        Assert.NotEqual(opened.Id, restored.Id);
        Assert.Equal(input, restored.Path);
        Assert.True(restored.Dirty);
        Assert.Equal(candidate.Version, restored.Version);
        await client.RunAsync("image.close", session: restored.Id);
    }

    public async Task DisposeAsync()
    {
        if (client is not null) await client.DisposeAsync();
        if (Directory.Exists(root)) Directory.Delete(root, recursive: true);
    }

    private static void CreateBitmap(string path)
    {
        const int width = 32, height = 16, row = width * 3;
        using var writer = new BinaryWriter(File.Create(path));
        writer.Write((ushort)0x4D42);
        writer.Write(54 + row * height);
        writer.Write(0);
        writer.Write(54);
        writer.Write(40);
        writer.Write(width);
        writer.Write(height);
        writer.Write((ushort)1);
        writer.Write((ushort)24);
        writer.Write(0);
        writer.Write(row * height);
        writer.Write(3780);
        writer.Write(3780);
        writer.Write(0);
        writer.Write(0);
        for (int i = 0; i < width * height; i++) writer.Write(new byte[] { 60, 80, 100 });
    }

    private static (int Red, int Green, int Blue) ReadBmpPixel(string path, int x, int y)
    {
        using var reader = new BinaryReader(File.OpenRead(path));
        Assert.Equal(0x4D42, reader.ReadUInt16());
        reader.BaseStream.Position = 10;
        int offset = reader.ReadInt32();
        reader.BaseStream.Position = 18;
        int width = reader.ReadInt32(), height = reader.ReadInt32();
        reader.BaseStream.Position = 28;
        int bytesPerPixel = reader.ReadUInt16() / 8;
        Assert.InRange(bytesPerPixel, 3, 4);
        int stride = (width * bytesPerPixel + 3) / 4 * 4;
        reader.BaseStream.Position = offset + (height < 0 ? y : height - 1 - y) * stride + x * bytesPerPixel;
        int blue = reader.ReadByte(), green = reader.ReadByte(), red = reader.ReadByte();
        return (red, green, blue);
    }
}

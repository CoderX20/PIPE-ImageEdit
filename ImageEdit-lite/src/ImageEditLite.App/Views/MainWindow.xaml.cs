using System.Collections.Concurrent;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using ImageEditLite.App.Controls;
using ImageEditLite.Core.Contracts;
using ImageEditLite.Core.Models;
using ImageEditLite.Infrastructure.Pipe;
using ImageEditLite.Infrastructure.Storage;
using Microsoft.Win32;

namespace ImageEditLite.App.Views;

public partial class MainWindow : Window
{
    private const string ImageFilter =
        "图像文件|*.png;*.jpg;*.jpeg;*.tif;*.tiff;*.bigtiff;*.bmp;*.webp|所有文件|*.*";
    private sealed record Tool(string Id, string Label);
    private static readonly Tool[] TraditionalTools =
    [
        new("sharpen", "边缘锐化"), new("contrast", "对比度"), new("color_balance", "色彩平衡"),
        new("denoise", "降噪"), new("crop", "裁剪"), new("mosaic", "马赛克")
    ];
    private static readonly Tool[] AiTools =
    [
        new("restore", "图像修复"), new("remove_watermark", "去除水印"),
        new("custom", "自定义指令")
    ];

    private readonly AppPaths paths = new();
    private readonly bool smoke;
    private readonly DispatcherTimer updateTimer, tilesTimer;
    private readonly Stopwatch elapsed = new();
    private readonly ConcurrentQueue<(int Operation, JsonElement Message)> updates = new();
    private readonly Queue<string> logs = new();
    private readonly Dictionary<string, JsonElement> toolSpecs = new();
    private PipeClient? pipe;
    private ImageSession? image;
    private JsonElement aiModels, modelList;
    private string? taskId;
    private string currentAction = "", phase = "", engineVersion = "";
    private double? progress;
    private int? engineElapsedMs;
    private int operation, tileSize = 512, displayEpoch;
    private bool initialized, busy, closing, exitApproved, tilesLoading, needPreview, suppressTelemetry, closedDuringTask;
    private bool logDirty;
    private UserSettings settings = new();

    private sealed record UserSettings(string Telemetry = "off", int IntervalMs = 1000, string? DefaultModel = null,
        Dictionary<string, string>? PortableManifests = null);

    public MainWindow() : this(null, false) { }

    internal MainWindow(string? initialPath, bool smoke)
    {
        this.smoke = smoke;
        InitializeComponent();
        updateTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(100) };
        updateTimer.Tick += (_, _) => ApplyUpdates();
        updateTimer.Start();
        tilesTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(80) };
        tilesTimer.Tick += RenderTiles;
        Viewport.ViewChanged += ChangeViewport;
        Viewport.SelectionChanged += RefreshControls;
        TraditionalChoice.ItemsSource = TraditionalTools;
        AiChoice.ItemsSource = AiTools;
        TraditionalChoice.SelectedIndex = AiChoice.SelectedIndex = 0;
        initialized = true;
        Loaded += async (_, _) =>
        {
            if (smoke)
            {
                await RunSmokeAsync(initialPath!);
                return;
            }
            if (await RunUiAsync("启动引擎", ConnectAsync) && initialPath is not null)
                await OpenAsync(initialPath);
        };
        Closing += OnClosing;
        PreviewKeyDown += OnShortcut;
        RefreshControls();
    }

    private PipeClient Pipe => pipe ?? throw new InvalidOperationException("PIPE 引擎尚未连接。");

    private async Task ConnectAsync()
    {
        var old = pipe;
        pipe = null;
        if (old is not null) await old.DisposeAsync();
        tileSize = paths.Prepare();
        var temp = Path.Combine(paths.Data, "temp");
        Environment.SetEnvironmentVariable("TEMP", temp);
        Environment.SetEnvironmentVariable("TMP", temp);
        if (File.Exists(paths.Settings))
            settings = JsonSerializer.Deserialize<UserSettings>(File.ReadAllText(paths.Settings)) ?? new();
        if (settings.Telemetry is not ("off" or "task" or "always") || settings.IntervalMs is < 500 or > 10000)
            throw new InvalidDataException("app.json 中的监控设置无效。");

        var connection = await PipeClient.ConnectAsync(paths);
        pipe = connection;
        connection.EventReceived += message =>
        {
            if (message.Text("event") is "hardware.metrics" or "model.metrics" or "resource.warning")
                Enqueue(-1, message);
        };
        _ = ObserveDisconnectAsync(connection);
        var info = await connection.RunAsync("engine.info");
        engineVersion = info.Text("version") ?? "";
        var capabilities = await connection.RunAsync("engine.capabilities");
        if (!Version.TryParse(engineVersion, out var version) || version < new Version(0, 3, 1) ||
            !capabilities.Field("commands").Items().Any(item => item.GetString() == "image.retain"))
        {
            pipe = null;
            await connection.DisposeAsync();
            throw new InvalidDataException("ImageEdit-lite V1.1.2 需要 PIPE V0.3.1 或更新版本。");
        }
        var commands = capabilities.Field("commands").Items().Select(item => item.GetString()).ToHashSet();
        modelEditingSupported = commands.Contains("model.config") && commands.Contains("model.update");
        using var config = JsonDocument.Parse(File.ReadAllText(paths.Config));
        historyLimit = Math.Clamp(config.RootElement.Field("history").Integer("maxSteps", 15), 0, 15);
        var operations = capabilities.Field("operations").Items().Select(item => item.GetString()).ToHashSet();
        toolSpecs.Clear();
        foreach (var tool in TraditionalTools.Where(t => operations.Contains(t.Id)))
            toolSpecs[tool.Id] = await connection.RunAsync("edit.describe", new { operation = tool.Id });
        TraditionalChoice.ItemsSource = TraditionalTools.Where(tool => toolSpecs.ContainsKey(tool.Id)).ToArray();
        TraditionalChoice.SelectedIndex = 0;
        BuildToolParameters();
        await RestorePortableModelsAsync();
        await RefreshModelsAsync();
        await SetTelemetryAsync(settings.Telemetry, settings.IntervalMs, save: false);
        var recoveries = (await connection.RunAsync("session.list")).Field("recoveries").Items().Count();
        if (recoveries > 0) Log($"发现 {recoveries} 个恢复项，可在设置菜单中打开。");
        Log($"PIPE {engineVersion} 已连接");
    }

    private async Task ObserveDisconnectAsync(PipeClient connection)
    {
        await connection.Closed;
        if (closing || pipe != connection) return;
        closedDuringTask = true;
        displayEpoch++;
        tilesTimer.Stop();
        taskId = null;
        TaskLabel.Text = "引擎已断开，可从设置菜单重启。";
        Log("PIPE 连接中断。可在重启后查看恢复项。");
        RefreshControls();
    }

    private async Task<bool> RunUiAsync(string label, Func<Task> body)
    {
        if (busy || closing) return false;
        busy = true;
        operation++;
        currentAction = label;
        phase = "";
        progress = null;
        engineElapsedMs = null;
        taskId = null;
        closedDuringTask = false;
        elapsed.Restart();
        RefreshControls();
        ApplyUpdates();
        try
        {
            await body();
            ApplyUpdates();
            TaskLabel.Text = label + "完成";
            return true;
        }
        catch (PipeException error) when (error.Code == "CANCELLED")
        {
            TaskLabel.Text = label + "已取消";
            Log(TaskLabel.Text);
            return false;
        }
        catch (Exception error)
        {
            TaskLabel.Text = closedDuringTask ? "引擎已断开，可从设置菜单重启。" : label + "失败";
            Report(label, error);
            return false;
        }
        finally
        {
            busy = false;
            taskId = null;
            elapsed.Stop();
            TaskProgress.IsIndeterminate = false;
            TaskProgress.Value = 0;
            if (image is null)
            {
                Viewport.ShowImage(0, 0, true);
                EmptyState.Visibility = Visibility.Visible;
            }
            RefreshControls();
            ChangeViewport();
        }
    }

    private Task<JsonElement> RunPipeAsync(string command, object? parameters = null, ImageSession? session = null)
    {
        int stamp = operation;
        return Pipe.RunAsync(command, parameters, session?.Id, session?.Version, message => Enqueue(stamp, message));
    }

    private void Enqueue(int stamp, JsonElement message)
    {
        updates.Enqueue((stamp, message));
        while (updates.Count > 1024) updates.TryDequeue(out _);
    }

    private void ApplyUpdates()
    {
        JsonElement hardware = default, model = default;
        while (updates.TryDequeue(out var item))
        {
            var message = item.Message;
            var name = message.Text("event");
            var data = message.Field("data");
            if (name == "hardware.metrics") { hardware = data; continue; }
            if (name == "model.metrics") { model = data; continue; }
            if (name == "resource.warning") { Log(data.Text("message") ?? "资源不足"); continue; }
            if (item.Operation != operation || !busy) continue;
            var id = message.Text("taskId") ?? message.Field("result").Text("taskId");
            if (id is not null) taskId = id;
            if (data.Field("elapsedMs").ValueKind == JsonValueKind.Number)
                engineElapsedMs = data.Integer("elapsedMs");
            if (name is "task.phase" or "task.progress")
            {
                phase = data.Text("message") ?? phase;
                if (name == "task.phase") progress = null;
                if (data.Field("progress") is { ValueKind: JsonValueKind.Number } amount)
                    progress = amount.GetDouble();
                else if (name == "task.progress") progress = null;
                if (name == "task.phase" && phase.Length > 0) Log(phase);
                if (image is null && data.Field("sourcePreview") is { ValueKind: JsonValueKind.Object } preview)
                    _ = ShowOpeningPreviewAsync(preview, item.Operation);
            }
            if (name == "task.log") Log(data.Text("message") ?? "");
            if (name == "task.terminating") phase = "正在终止任务";
        }
        if (hardware.ValueKind != JsonValueKind.Undefined && settings.Telemetry != "off")
            HardwareMetrics.ShowSample(hardware);
        if (model.ValueKind != JsonValueKind.Undefined) ModelMetrics.Text = FormatMetrics(model);
        if (busy)
        {
            var duration = engineElapsedMs is int ms ? TimeSpan.FromMilliseconds(ms) : elapsed.Elapsed;
            TaskLabel.Text = $"{currentAction}   {phase}   {duration:hh\\:mm\\:ss}";
            TaskProgress.IsIndeterminate = !progress.HasValue;
            TaskProgress.Value = progress ?? 0;
            CancelButton.IsEnabled = taskId is not null && pipe?.IsConnected == true;
        }
        if (logDirty)
        {
            LogBox.Text = string.Join(Environment.NewLine, logs);
            LogBox.ScrollToEnd();
            logDirty = false;
        }
    }

    private void Log(string message)
    {
        if (string.IsNullOrWhiteSpace(message)) return;
        if (logs.Count == 1000) logs.Dequeue();
        logs.Enqueue($"{DateTime.Now:HH:mm:ss}  {message}");
        logDirty = true;
    }

    private void Report(string operationLabel, Exception error)
    {
        string message = error is PipeException { Code: "AI_ALIGNMENT_FAILED" }
            ? "生成结果与选区边缘的原图结构无法可靠对齐，本次未提交。可缩小选区，或调整指令后重新生成。"
            : error is PipeException engine ? $"{engine.Message} ({engine.Code})" : error.Message;
        Log($"{operationLabel} · {message}");
        if (!closing && !smoke) MessageBox.Show(this, message, operationLabel, MessageBoxButton.OK, MessageBoxImage.Error);
    }

    private void RefreshControls()
    {
        if (!initialized) return;
        bool connected = pipe?.IsConnected == true;
        bool idle = connected && !busy && !closing;
        bool hasImage = image is not null;
        OpenButton.IsEnabled = OpenMenu.IsEnabled = idle;
        SaveButton.IsEnabled = SaveMenu.IsEnabled = idle && image?.Dirty == true;
        SaveAsButton.IsEnabled = SaveAsMenu.IsEnabled = CloseMenu.IsEnabled = idle && hasImage;
        InfoMenu.IsEnabled = hasImage;
        UndoButton.IsEnabled = UndoMenu.IsEnabled = idle && image?.CanUndo == true;
        RedoButton.IsEnabled = RedoMenu.IsEnabled = idle && image?.CanRedo == true;
        SelectionTools.IsEnabled = hasImage;
        ModelsMenu.IsEnabled = AiModelsButton.IsEnabled = RecoverMenu.IsEnabled = CacheMenu.IsEnabled = idle;
        ProcessMenu.IsEnabled = connected;
        RestartMenu.IsEnabled = !busy && !closing;
        PreferencesMenu.IsEnabled = idle;
        TelemetryChoice.IsEnabled = connected && !closing;
        CancelButton.IsEnabled = busy && connected && taskId is not null;
        TerminateButton.IsEnabled = busy && connected;
        EngineBadge.Text = connected ? $"PIPE {engineVersion} · 已连接" : busy ? "PIPE · 正在启动" : "PIPE · 未连接";
        StatusRight.Text = AiModel.SelectedValue is string name ? $"模型  {name}" : "未选择 AI 模型";
        RefreshAiHint();
        if (image is { } session)
        {
            Title = $"{session.Path}{(session.Dirty ? " *" : "")} — ImageEdit-lite";
            string dpi = session.Metadata.Field("dpi").ValueKind == JsonValueKind.Array
                ? $"  ·  DPI {string.Join(" × ", session.Metadata.Field("dpi").Items())}" : "";
            ImageStatus.Text = $"{session.Width} × {session.Height} px  ·  {session.BitDepth} 位{dpi}";
        }
        else
        {
            Title = "ImageEdit-lite";
            ImageStatus.Text = "未打开图像";
        }

        string? reason = Viewport.SelectionError ?? (!Viewport.SelectionReady ? "请先闭合选区或按 Esc 清除。" : null);
        if (idle && hasImage && reason is null) reason = ToolUnavailable();
        SelectionStatus.Text = reason ?? (Viewport.RegionType switch
        {
            "rectangle" => "矩形选区",
            "polygon" => "多边形选区",
            _ => "编辑范围：全图"
        });
        ApplyButton.IsEnabled = idle && hasImage && reason is null;
    }

    private void ChangeViewport()
    {
        if (!initialized) return;
        ZoomLabel.Text = image is null && EmptyState.Visibility == Visibility.Visible
            ? "—" : $"{Viewport.ZoomPercent:0.##}%";
        tilesTimer.Stop();
        if (image is not null && !busy && !closing && pipe?.IsConnected == true) tilesTimer.Start();
    }

    private async void RenderTiles(object? sender, EventArgs e)
    {
        tilesTimer.Stop();
        if (tilesLoading || busy || closing || image is not { } session || pipe is not { IsConnected: true } connection)
            return;
        tilesLoading = true;
        int stamp = displayEpoch;
        try
        {
            if (needPreview)
            {
                needPreview = false;
                var preview = await connection.RunAsync("image.preview", session: session.Id, version: session.Version);
                var bitmap = await DecodeAsync(preview);
                if (stamp == displayEpoch && !closing) Viewport.ShowPreview(bitmap);
            }
            var visited = new HashSet<TileKey>();
            while (!busy && !closing && stamp == displayEpoch && connection.IsConnected)
            {
                var next = Viewport.VisibleTiles(tileSize)
                    .Where(key => !visited.Contains(key) && !Viewport.HasTile(key))
                    .Select(key => (TileKey?)key).FirstOrDefault();
                if (next is not { } key) return;
                visited.Add(key);
                var result = await connection.RunAsync("image.tile",
                    new { level = key.Level, col = key.Col, row = key.Row }, session.Id, session.Version);
                if (stamp != displayEpoch || closing) return;
                var bitmap = await DecodeAsync(result);
                if (stamp == displayEpoch && !closing && result.Integer("version") == session.Version)
                    Viewport.SetTile(key, bitmap, result.Integer("x"), result.Integer("y"));
            }
        }
        catch (Exception error)
        {
            if (!closing && stamp == displayEpoch && !busy) Log("显示瓦片 · " + error.Message);
        }
        finally
        {
            tilesLoading = false;
            if (stamp != displayEpoch) ChangeViewport();
        }
    }

    private Task<BitmapSource> DecodeAsync(JsonElement display) => Task.Run<BitmapSource>(() =>
    {
        var path = display.Text("path") ?? throw new InvalidDataException("PIPE 未返回显示文件路径。");
        if (!paths.OwnsDisplayFile(path)) throw new InvalidDataException("PIPE 返回了缓存目录外的显示文件。");
        using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete);
        var bitmap = new BitmapImage();
        bitmap.BeginInit();
        bitmap.CacheOption = BitmapCacheOption.OnLoad;
        bitmap.StreamSource = stream;
        bitmap.EndInit();
        bitmap.Freeze();
        return bitmap;
    });

    private async Task ShowOpeningPreviewAsync(JsonElement preview, int stamp)
    {
        try
        {
            var bitmap = await DecodeAsync(preview);
            if (busy && !closing && operation == stamp && image is null)
            {
                EmptyState.Visibility = Visibility.Collapsed;
                Viewport.ShowImage(preview.Integer("sourceWidth"), preview.Integer("sourceHeight"), true);
                Viewport.ShowPreview(bitmap);
            }
        }
        catch (Exception error) { Log("源预览 · " + error.Message); }
    }

    private async Task SetImageAsync(JsonElement state, bool reset = false)
    {
        var next = ImageSession.From(state);
        if (image?.Id != next.Id)
        {
            historyVersions = [next.Version];
            historyIndex = 0;
        }
        next = next with { CanUndo = historyIndex > 0, CanRedo = historyIndex + 1 < historyVersions.Count };
        bool changed = image?.Id != next.Id || image.Version != next.Version;
        bool resetView = reset || image?.Id != next.Id || image.Width != next.Width || image.Height != next.Height;
        image = next;
        if (changed)
        {
            displayEpoch++;
            EmptyState.Visibility = Visibility.Collapsed;
            Viewport.ShowImage(next.Width, next.Height, resetView);
            needPreview = true;
            if (state.Field("preview") is { ValueKind: JsonValueKind.Object } preview)
            {
                try { Viewport.ShowPreview(await DecodeAsync(preview)); needPreview = false; }
                catch (Exception error) { Log("预览 · " + error.Message); }
            }
        }
        RefreshControls();
    }

    private void DropImage()
    {
        image = null;
        historyVersions.Clear();
        historyIndex = 0;
        displayEpoch++;
        needPreview = false;
        tilesTimer.Stop();
        Viewport.ShowImage(0, 0, true);
        EmptyState.Visibility = Visibility.Visible;
        ChangeViewport();
        RefreshControls();
    }

    private void FitClick(object sender, RoutedEventArgs e) => Viewport.Fit();
    private void ActualClick(object sender, RoutedEventArgs e) => Viewport.ActualSize();
    private void ZoomInClick(object sender, RoutedEventArgs e) => Viewport.Zoom(1.2);
    private void ZoomOutClick(object sender, RoutedEventArgs e) => Viewport.Zoom(1 / 1.2);
    private void SelectionModeClick(object sender, RoutedEventArgs e)
    {
        if (Viewport is not null && sender is RadioButton { Tag: string tag }) Viewport.Mode = Enum.Parse<Controls.SelectionMode>(tag);
    }
    private void ClearSelectionClick(object sender, RoutedEventArgs e) => Viewport.ClearSelection();
    private void ClearLogClick(object sender, RoutedEventArgs e) { logs.Clear(); logDirty = true; }
    private void ExitClick(object sender, RoutedEventArgs e) => Close();
    private void AboutClick(object sender, RoutedEventArgs e)
    {
        var appVersion = typeof(MainWindow).Assembly
            .GetCustomAttribute<AssemblyInformationalVersionAttribute>()?.InformationalVersion;
        MessageBox.Show(this, $"ImageEdit-lite V{appVersion}\n本地图像编辑器 · PIPE {engineVersion}", "关于", MessageBoxButton.OK);
    }

    private void OnShortcut(object sender, KeyEventArgs e)
    {
        if ((Keyboard.Modifiers & ModifierKeys.Control) == 0) return;
        if (e.OriginalSource is System.Windows.Controls.Primitives.TextBoxBase && e.Key is Key.Z or Key.Y) return;
        bool shift = (Keyboard.Modifiers & ModifierKeys.Shift) != 0;
        switch (e.Key)
        {
            case Key.O when OpenButton.IsEnabled: OpenClick(this, e); break;
            case Key.S when shift && SaveAsButton.IsEnabled: SaveAsClick(this, e); break;
            case Key.S when SaveButton.IsEnabled: SaveClick(this, e); break;
            case Key.Z when shift && RedoButton.IsEnabled:
            case Key.Y when RedoButton.IsEnabled: RedoClick(this, e); break;
            case Key.Z when !shift && UndoButton.IsEnabled: UndoClick(this, e); break;
            default: return;
        }
        e.Handled = true;
    }
}

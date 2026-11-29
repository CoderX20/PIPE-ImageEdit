using System.Globalization;
using System.IO;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using ImageEditLite.Core.Contracts;
using ImageEditLite.Infrastructure.Storage;
using Microsoft.Win32;

namespace ImageEditLite.App.Views;

public partial class MainWindow
{
    private async Task RefreshModelsAsync()
    {
        modelList = (await RunPipeAsync("model.list")).Field("models");
        aiModels = (await RunPipeAsync("ai.list")).Field("models");
        UpdateAiChoices();
    }

    private async Task RestorePortableModelsAsync()
    {
        if (settings.PortableManifests is not { Count: > 0 } references) return;
        var models = (await RunPipeAsync("model.list")).Field("models").Items()
            .Where(item => item.Text("id") is not null).ToDictionary(item => item.Text("id")!);
        foreach (var (id, relative) in references)
        {
            if (models.TryGetValue(id, out var registered) && registered.Text("status") != "invalid") continue;
            if (paths.ResolveModelReference(relative) is not { } manifest)
            {
                Log($"模型 {id} 的本地清单已缺失：{relative}");
                continue;
            }
            try
            {
                using var source = JsonDocument.Parse(File.ReadAllText(manifest));
                if (source.RootElement.Text("id") != id)
                    throw new InvalidDataException("清单 ID 已改变，请在模型管理中重新添加。");
                if (registered.ValueKind != JsonValueKind.Undefined)
                    await RunPipeAsync("model.remove", new { id });
                await RunPipeAsync("model.add", new { manifest });
            }
            catch (Exception error) { Log($"恢复模型 {id} · {error.Message}"); }
        }
    }

    private async void ModelsClick(object sender, RoutedEventArgs e)
    {
        if (!await RunUiAsync("查询模型", RefreshModelsAsync)) return;
        var models = modelList.Items().Where(item => item.Text("id") != "mock").ToArray();
        var dialog = new FormDialog(this, "模型管理", "继续", 585);
        dialog.AddParagraph("可选择本地权重及配套组件，或导入本地模型清单。");
        foreach (var model in models)
        {
            string state = model.Text("status") switch
            {
                "ready" => "可用", "loaded" => "已加载", "invalid" => "不可用", var other => other ?? "未知"
            };
            string capabilities = string.Join("、", model.Field("capabilities").Items().Select(c => c.ToString()));
            dialog.AddParagraph($"{ModelLabel(model)}   ·   {state}" +
                           (capabilities.Length == 0 ? "" : $"\n{capabilities}") +
                           (model.Text("error") is { } error ? $"\n{error}" : ""));
        }
        if (models.Length == 0) dialog.AddParagraph("当前没有可用模型。");
        var action = dialog.AddChoice("操作", ["选择模型文件…", "验证选中模型", "加载 ONNX 模型", "卸载 ONNX 模型",
            "将选中模型设为默认", "注销选中模型", "导入模型清单…"]);
        var selection = dialog.AddChoice("已配置模型", models.Select(item => item.Text("id") ?? ""));
        void ValidateChoice() => dialog.Accept.IsEnabled = action.SelectedIndex is 0 or 6 ||
            (selection.SelectedIndex >= 0 && (action.SelectedIndex is not (2 or 3)
                || models[selection.SelectedIndex].Text("backend") == "onnx") &&
                (action.SelectedIndex != 4 || models[selection.SelectedIndex].Text("status") != "invalid"));
        action.SelectionChanged += (_, _) => ValidateChoice();
        selection.SelectionChanged += (_, _) => ValidateChoice();
        ValidateChoice();
        if (dialog.ShowDialog() != true) return;
        if (action.SelectedIndex == 6)
        {
            var file = new OpenFileDialog { Title = "导入本地模型清单", Filter = "模型清单|*.json", CheckFileExists = true };
            if (file.ShowDialog(this) == true)
                await RunUiAsync("导入模型清单", async () =>
                {
                    var model = await RunPipeAsync("model.add", new { manifest = file.FileName });
                    var importedId = model.Text("id");
                    SaveSettings(settings with { DefaultModel = importedId });
                    await RefreshModelsAsync();
                    AiModel.SelectedValue = importedId;
                });
            return;
        }
        if (action.SelectedIndex == 0)
        {
            var file = new OpenFileDialog
            {
                Title = "选择模型文件", Filter = "模型权重|*.gguf;*.safetensors|GGUF|*.gguf|Safetensors|*.safetensors",
                CheckFileExists = true
            };
            if (file.ShowDialog(this) == true)
                await RunUiAsync("识别并验证模型", () => ImportModelAsync(file.FileName));
            return;
        }
        if (selection.SelectedItem is not string id) return;
        if (action.SelectedIndex == 4)
        {
            await RunUiAsync("设置默认模型", () =>
            {
                SaveSettings(settings with { DefaultModel = id });
                AiModel.SelectedValue = id;
                return Task.CompletedTask;
            });
            return;
        }
        var command = action.SelectedIndex switch
        {
            1 => "model.validate", 2 => "model.load", 3 => "model.unload", 5 => "model.remove", _ => ""
        };
        if (command == "model.remove" && MessageBox.Show(this, $"注销模型 {id}？权重文件会保留。", "注销模型",
            MessageBoxButton.YesNo, MessageBoxImage.Question) != MessageBoxResult.Yes) return;
        await RunUiAsync(action.SelectedItem?.ToString() ?? "模型管理", async () =>
        {
            var result = await RunPipeAsync(command, new { id });
            if (command == "model.validate")
                MessageBox.Show(this, $"模型 {id} 已通过验证。\n后端：{result.Text("backend")}",
                    "模型验证", MessageBoxButton.OK, MessageBoxImage.Information);
            if (command == "model.remove")
            {
                var references = settings.PortableManifests is { } previous
                    ? new Dictionary<string, string>(previous) : new Dictionary<string, string>();
                references.Remove(id);
                SaveSettings(settings with
                {
                    DefaultModel = settings.DefaultModel == id ? null : settings.DefaultModel,
                    PortableManifests = references
                });
            }
            await RefreshModelsAsync();
        });
    }

    private async Task ImportModelAsync(string file)
    {
        var inspected = await RunPipeAsync("model.inspect_file", new { input = file, configure = true });
        if (inspected.Text("existingId") is { } builtIn)
        {
            SaveSettings(settings with { DefaultModel = builtIn });
            await RefreshModelsAsync();
            AiModel.SelectedValue = builtIn;
            return;
        }
        var description = JsonNode.Parse(inspected.Field("manifest").GetRawText())!.AsObject();
        string id = description["id"]!.GetValue<string>();
        if (FindModel(id).ValueKind != JsonValueKind.Undefined)
        {
            await RunPipeAsync("model.validate", new { id });
            SaveSettings(settings with { DefaultModel = id });
            AiModel.SelectedValue = id;
            return;
        }
        var directory = paths.PrepareModelManifests();
        var manifest = Path.Combine(directory, id + ".json");
        var files = description["files"]!.AsObject();
        if (description["variant"]?.GetValue<string>() is { } variant)
        {
            var dialog = new FormDialog(this, $"配置 FLUX.2 Klein {variant.ToUpperInvariant()}");
            var encoder = AddModelFile(dialog, variant == "9b" ? "Qwen3 8B 文本编码器" : "Qwen3 4B 文本编码器",
                files["textEncoder"]?.GetValue<string>() ?? "");
            var vae = AddModelFile(dialog, "FLUX.2 VAE", files["vae"]?.GetValue<string>() ?? "");
            TextBox? adapter = null;
            TextBox? scale = null;
            if (inspected.Field("supportsAdapters").ValueKind == JsonValueKind.True)
            {
                adapter = AddModelFile(dialog, "LoRA（可选）", "", "Safetensors|*.safetensors");
                scale = dialog.AddInput("LoRA 权重", "1");
            }
            if (dialog.ShowDialog() != true) return;
            files["textEncoder"] = encoder.Text.Trim();
            files["vae"] = vae.Text.Trim();
            if (!string.IsNullOrWhiteSpace(adapter?.Text))
            {
                if (!double.TryParse(scale!.Text, NumberStyles.Float, CultureInfo.CurrentCulture, out var weight)
                    || !double.IsFinite(weight))
                    throw new InvalidDataException("请输入有效的 LoRA 权重。");
                description["adapters"] = new JsonArray(new JsonObject
                {
                    ["path"] = adapter.Text.Trim(), ["baseVariant"] = variant, ["scale"] = weight
                });
            }
        }
        foreach (string role in files.Select(entry => entry.Key).ToArray())
        {
            string absolute = files[role]!.GetValue<string>();
            if (Path.GetRelativePath(paths.Root, absolute) is { } relativeRoot
                && !Path.IsPathRooted(relativeRoot) && relativeRoot != ".." &&
                !relativeRoot.StartsWith(".." + Path.DirectorySeparatorChar, StringComparison.Ordinal))
                files[role] = Path.GetRelativePath(directory, absolute);
        }
        AppPaths.SaveJson(manifest, description);
        await RunPipeAsync("model.add", new { manifest });
        var references = settings.PortableManifests is { } previous
            ? new Dictionary<string, string>(previous) : new Dictionary<string, string>();
        references[id] = paths.ModelReference(manifest)!;
        SaveSettings(settings with { DefaultModel = id, PortableManifests = references });
        await RefreshModelsAsync();
        AiModel.SelectedValue = id;
    }

    private TextBox AddModelFile(FormDialog dialog, string label, string value,
        string filter = "模型组件|*.gguf;*.safetensors")
    {
        var input = dialog.AddInput(label, value);
        var browse = new Button { Content = "浏览…", HorizontalAlignment = HorizontalAlignment.Left };
        browse.Click += (_, _) =>
        {
            var picker = new OpenFileDialog { Title = label, Filter = filter, CheckFileExists = true };
            if (picker.ShowDialog(dialog) == true) input.Text = picker.FileName;
        };
        dialog.Body.Children.Add(browse);
        return input;
    }

    private async void PreferencesClick(object sender, RoutedEventArgs e)
    {
        JsonObject config;
        try
        {
            config = JsonNode.Parse(File.ReadAllText(paths.Config))?.AsObject()
                ?? throw new InvalidDataException("PIPE 配置必须为 JSON 对象。");
        }
        catch (Exception error) { Report("读取设置", error); return; }

        var original = config.DeepClone();
        var dialog = new FormDialog(this, "软件设置", "应用设置", 510);
        dialog.AddParagraph($"本地离线运行   ·   {paths.Root}");
        var tabs = new TabControl { Margin = new Thickness(0, 0, 0, 10) };
        dialog.Body.Children.Add(tabs);
        var telemetry = new StackPanel { Margin = new Thickness(10) };
        var performance = new StackPanel { Margin = new Thickness(10) };
        tabs.Items.Add(new TabItem { Header = "监控", Content = telemetry });
        tabs.Items.Add(new TabItem { Header = "性能", Content = performance });
        telemetry.Children.Add(new TextBlock { Text = "硬件采集方式" });
        var mode = new ComboBox
        {
            ItemsSource = new[] { "关闭", "仅任务期间", "持续采集" },
            SelectedIndex = settings.Telemetry == "off" ? 0 : settings.Telemetry == "task" ? 1 : 2,
            Margin = new Thickness(0, 3, 0, 10)
        };
        telemetry.Children.Add(mode);
        var interval = AddSetting(telemetry, "硬件采样间隔（500–10000 毫秒）", settings.IntervalMs);
        performance.Children.Add(new TextBlock { Text = "从预设开始，也可直接调整下方参数" });
        var preset = new ComboBox
        {
            ItemsSource = new[] { "当前配置", "标准", "节省内存" }, SelectedIndex = 0,
            Margin = new Thickness(0, 3, 0, 10)
        };
        performance.Children.Add(preset);
        var threads = AddSetting(performance, "CPU 线程（0 为自动）", ReadInt(config, "engine", "threads", 0));
        var memory = AddSetting(performance, "任务内存上限（MiB，0 为不限）", ReadInt(config, "engine", "memoryLimitMB", 0));
        var cache = AddSetting(performance, "像素块内存缓存（MiB）", ReadInt(config, "image", "memoryCacheMB", 256));
        var maxDisk = AddSetting(performance, "工作区磁盘上限（MiB）", ReadInt(config, "workspace", "maxCacheSizeMB", 20480));
        var steps = AddSetting(performance, "可撤销次数（0–15）", ReadInt(config, "history", "maxSteps", 15));
        var unload = AddSetting(performance, "ONNX 空闲卸载时间（秒）", ReadInt(config, "inference", "idleTimeoutSeconds", 600));
        var restart = new CheckBox { Content = "性能设置有变化时立即重启引擎", Margin = new Thickness(0, 3, 0, 9) };
        dialog.Body.Children.Add(restart);
        dialog.AddParagraph("监控立即生效。性能设置在引擎重启后生效。");
        var originalFields = new[] { threads, memory, cache, maxDisk, steps, unload }.Select(box => box.Text).ToArray();
        preset.SelectionChanged += (_, _) =>
        {
            string[] values = preset.SelectedIndex switch
            {
                1 => ["0", "0", "256", "20480", "15", "600"],
                2 => ["2", "0", "64", "10240", "5", "120"],
                _ => originalFields
            };
            var inputs = new[] { threads, memory, cache, maxDisk, steps, unload };
            for (int index = 0; index < inputs.Length; index++) inputs[index].Text = values[index];
        };
        if (dialog.ShowDialog() != true) return;

        var fields = new (TextBox Input, string Section, string Name, int Min, int Max)[]
        {
            (threads, "engine", "threads", 0, int.MaxValue), (memory, "engine", "memoryLimitMB", 0, int.MaxValue),
            (cache, "image", "memoryCacheMB", 0, int.MaxValue), (maxDisk, "workspace", "maxCacheSizeMB", 1, int.MaxValue),
            (steps, "history", "maxSteps", 0, 15),
            (unload, "inference", "idleTimeoutSeconds", 1, int.MaxValue)
        };
        if (!int.TryParse(interval.Text, out int intervalMs) || intervalMs is < 500 or > 10000 ||
            fields.Any(item => !int.TryParse(item.Input.Text, out int value) || value < item.Min || value > item.Max))
        {
            MessageBox.Show(this, "请输入范围内的整数。", "软件设置");
            return;
        }
        foreach (var item in fields)
        {
            if (config[item.Section] is not JsonObject) config[item.Section] = new JsonObject();
            config[item.Section]![item.Name] = int.Parse(item.Input.Text);
        }
        bool changed = !JsonNode.DeepEquals(original, config);
        bool saved = await RunUiAsync("应用设置", async () =>
        {
            if (changed) AppPaths.SaveJson(paths.Config, config);
            await SetTelemetryAsync(mode.SelectedIndex == 0 ? "off" : mode.SelectedIndex == 1 ? "task" : "always",
                intervalMs, save: true);
        });
        if (saved && changed && restart.IsChecked == true) await RestartEngineAsync();
    }

    private static int ReadInt(JsonObject json, string section, string key, int fallback) =>
        json[section]?[key]?.GetValue<int>() ?? fallback;

    private static TextBox AddSetting(Panel panel, string label, int value)
    {
        panel.Children.Add(new TextBlock { Text = label, TextWrapping = TextWrapping.Wrap });
        var result = new TextBox { Text = value.ToString(CultureInfo.CurrentCulture), Margin = new Thickness(0, 3, 0, 8) };
        panel.Children.Add(result);
        return result;
    }

    private void SaveSettings(UserSettings value)
    {
        AppPaths.SaveJson(paths.Settings, value);
        settings = value;
    }

    private async Task SetTelemetryAsync(string mode, int interval, bool save)
    {
        await Pipe.ControlAsync("telemetry.configure", new { mode, intervalMs = interval });
        if (save) SaveSettings(settings with { Telemetry = mode, IntervalMs = interval });
        suppressTelemetry = true;
        try { TelemetryChoice.SelectedIndex = mode == "off" ? 0 : mode == "task" ? 1 : 2; }
        finally { suppressTelemetry = false; }
        HardwareMetrics.Reset(mode == "off" ? "采集已关闭" : "等待采样…");
    }

    private async void TelemetryChanged(object sender, SelectionChangedEventArgs e)
    {
        if (!initialized || suppressTelemetry || pipe?.IsConnected != true ||
            TelemetryChoice.SelectedItem is not ComboBoxItem { Tag: string mode }) return;
        try
        {
            TelemetryChoice.IsEnabled = false;
            await SetTelemetryAsync(mode, settings.IntervalMs, save: true);
        }
        catch (Exception error)
        {
            Report("设置监控", error);
            suppressTelemetry = true;
            TelemetryChoice.SelectedIndex = settings.Telemetry == "off" ? 0 : settings.Telemetry == "task" ? 1 : 2;
            suppressTelemetry = false;
        }
        finally { RefreshControls(); }
    }

    private async void CacheClick(object sender, RoutedEventArgs e)
    {
        JsonElement info = default;
        if (!await RunUiAsync("查询缓存", async () => info = await RunPipeAsync("cache.info"))) return;
        var dialog = new FormDialog(this, "资源与缓存", "检查可清理空间", 590);
        dialog.AddParagraph($"工作区\n{paths.Workspace}");
        try
        {
            var drive = new DriveInfo(Path.GetPathRoot(paths.Workspace)!);
            dialog.AddParagraph($"磁盘可用空间：{Bytes(drive.AvailableFreeSpace)}");
        }
        catch (IOException) { dialog.AddParagraph("磁盘可用空间：未知"); }
        dialog.AddParagraph($"当前实例缓存：{CacheBytes(info, "activeBytes")}");
        var categories = info.Field("categories");
        dialog.AddParagraph(string.Join(Environment.NewLine,
            $"图像瓦片：{CacheBytes(categories, "blocks")}",
            $"预览缓存：{CacheBytes(categories, "display")}",
            $"图像索引：{CacheBytes(categories, "index")}",
            $"恢复数据：{CacheBytes(categories, "recovery")}",
            $"临时与控制文件：{CacheBytes(categories, "temporaryAndControl")}"));
        var recovery = info.Field("recoveries");
        int? recoveryCount = recovery.ValueKind == JsonValueKind.Array ? recovery.Items().Count() : null;
        dialog.AddParagraph(recoveryCount switch
        {
            0 => "无待恢复数据",
            int count => $"待恢复图像：{count} 项",
            _ => "待恢复图像：未知"
        });
        var scopeChoice = dialog.AddChoice("清理范围",
            ["空闲实例缓存", "当前会话未引用数据", "未保存的恢复数据"]);
        if (dialog.ShowDialog() != true) return;
        string scope = scopeChoice.SelectedIndex switch { 1 => "session", 2 => "recovery", _ => "unused" };
        JsonElement estimate = default;
        if (!await RunUiAsync("估算待清理数据",
              async () => estimate = await RunPipeAsync("cache.clean", new { scope, dryRun = true }))) return;
        if (CacheNumber(estimate, "eligibleBytes") == 0)
        {
            var failures = estimate.Field("failures").Items().ToArray();
            if (failures.Length == 0)
                MessageBox.Show(this, "没有可清理的数据。", "清理缓存");
            else
            {
                var report = new FormDialog(this, "缓存检查结果", "关闭", 565);
                report.AddParagraph("已检查的位置没有可清理的数据。");
                AddCacheFailures(report, "检查失败", failures);
                report.ShowDialog();
            }
            return;
        }
        string size = CacheBytes(estimate, "eligibleBytes");
        var warning = scope == "recovery" ? "恢复数据删除后无法找回。\n" : "";
        if (MessageBox.Show(this, $"预计可释放 {size}。\n{warning}是否继续？", "清理缓存",
            MessageBoxButton.YesNo, MessageBoxImage.Warning) != MessageBoxResult.Yes) return;
        await RunUiAsync("清理缓存", async () =>
        {
            var result = await RunPipeAsync("cache.clean", new { scope, dryRun = false, confirmDiscard = scope == "recovery" });
            var report = new FormDialog(this, "缓存清理结果", "关闭", 565);
            report.AddParagraph(string.Join(Environment.NewLine,
                $"实际释放：{CacheBytes(result, "reclaimedBytes")}",
                $"已跳过：{CacheBytes(result, "skippedBytes")}",
                $"清理耗时：{(CacheNumber(result, "elapsedMs") is long elapsed ? $"{elapsed} ms" : "未知")}"));
            AddCacheFailures(report, "清理失败", result.Field("failures").Items().ToArray());
            report.ShowDialog();
        });
    }

    private static void AddCacheFailures(FormDialog report, string label, JsonElement[] failures)
    {
        if (failures.Length == 0) return;
        report.AddParagraph($"{label}：{failures.Length} 项");
        foreach (var failure in failures)
            report.AddParagraph($"{failure.Text("path") ?? "未知路径"}\n{failure.Text("reason") ?? "原因未知"}");
    }

    private async void ProcessesClick(object sender, RoutedEventArgs e)
    {
        try
        {
            var result = await Pipe.ControlAsync("engine.processes");
            var dialog = new FormDialog(this, "运行进程", "关闭", 560);
            dialog.AddParagraph($"引擎实例：{result.Text("instanceId")}");
            foreach (var proc in result.Field("processes").Items())
            {
                var rss = proc.Field("rssBytes");
                dialog.AddParagraph($"{proc.Text("role")}  ·  PID {proc.Integer("pid")}  ·  {proc.Text("status")}  ·  " +
                               (rss.TryGetInt64(out long size) ? Bytes(size) : "N/A") +
                               (proc.Text("taskId") is { } id ? $"\n任务 {id}" : ""));
            }
            dialog.ShowDialog();
        }
        catch (Exception error) { Report("查询进程", error); }
    }

    private static long? CacheNumber(JsonElement value, string key) =>
        value.Field(key) is { ValueKind: JsonValueKind.Number } field &&
        field.TryGetInt64(out long number) && number >= 0 ? number : null;

    private static string CacheBytes(JsonElement value, string key) =>
        CacheNumber(value, key) is long size ? Bytes(size) : "未知";

    private static string Bytes(long bytes) => bytes switch
    {
        >= 1073741824 => $"{bytes / 1073741824.0:0.##} GiB",
        >= 1048576 => $"{bytes / 1048576.0:0.##} MiB",
        >= 1024 => $"{bytes / 1024.0:0.##} KiB",
        _ => $"{bytes} B"
    };

    private static string FormatMetrics(JsonElement value)
    {
        if (value.ValueKind != JsonValueKind.Object) return "N/A";
        return string.Join(Environment.NewLine, value.EnumerateObject().Select(field =>
        {
            var text = field.Value.ValueKind switch
            {
                JsonValueKind.Null => "N/A",
                JsonValueKind.Array when field.Name.EndsWith("Resolution", StringComparison.Ordinal) || field.Name == "dpi"
                    => string.Join(" × ", field.Value.Items()),
                JsonValueKind.Array or JsonValueKind.Object => JsonSerializer.Serialize(field.Value,
                    new JsonSerializerOptions { WriteIndented = true }),
                JsonValueKind.Number when field.Name.EndsWith("Bytes", StringComparison.Ordinal) &&
                    field.Value.TryGetInt64(out long size) => Bytes(size),
                JsonValueKind.Number when field.Name.EndsWith("Ms", StringComparison.Ordinal) => field.Value + " ms",
                _ => field.Value.ToString()
            };
            string label = field.Name switch
            {
                "width" => "宽度", "height" => "高度", "bitDepth" => "位深", "channels" => "通道数",
                "pageCount" => "总页数", "fileSizeBytes" => "文件体积", "estimatedDecodedBytes" => "解码体积",
                "colorSpace" => "色彩空间", "alpha" => "透明通道", "modelId" => "模型", "backend" => "后端",
                "sourceResolution" => "原像素处理范围", "inputResolution" => "模型输入分辨率", "outputResolution" => "模型输出分辨率",
                "loadElapsedMs" => "加载耗时", "inferenceElapsedMs" => "推理耗时",
                "promptTokens" => "输入 Token", "completionTokens" => "输出 Token", "tokensPerSecond" => "Token/s",
                "currentStep" => "当前步数", "totalSteps" => "总步数", "secondsPerStep" => "秒/步",
                "stepsPerSecond" => "步/秒", "eligibleBytes" => "可回收", "reclaimedBytes" => "已回收",
                "skippedBytes" => "已跳过", "failures" => "失败", _ => field.Name
            };
            return $"{label}  {text}";
        }));
    }
}

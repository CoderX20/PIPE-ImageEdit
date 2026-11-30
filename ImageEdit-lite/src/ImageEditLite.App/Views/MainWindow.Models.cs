using System.Globalization;
using System.IO;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Input;
using System.Windows.Media;
using ImageEditLite.Core.Contracts;
using ImageEditLite.Infrastructure.Pipe;
using ImageEditLite.Infrastructure.Storage;
using Microsoft.Win32;

namespace ImageEditLite.App.Views;

public partial class MainWindow
{
    private string? engineDefaultModel;
    private bool modelEditingSupported;

    private async Task RefreshModelsAsync(Func<bool>? accept = null)
    {
        var list = await RunPipeAsync("model.list", new { check = true });
        if (accept?.Invoke() == false) return;
        var choices = (await RunPipeAsync("ai.list")).Field("models");
        if (accept?.Invoke() == false) return;
        modelList = list.Field("models");
        aiModels = choices;
        engineDefaultModel = list.Text("defaultId");
        UpdateAiChoices();
    }

    private async Task RestorePortableModelsAsync()
    {
        if (!modelEditingSupported || settings.PortableManifests is not { Count: > 0 } references) return;
        var models = (await RunPipeAsync("model.list")).Field("models").Items()
            .Where(item => item.Text("id") is not null).ToDictionary(item => item.Text("id")!);
        foreach (var (id, relative) in references)
        {
            if (paths.ResolveModelReference(relative) is not { } manifest) continue;
            bool registered = models.TryGetValue(id, out var model);
            if (registered && (model.Text("status") != "invalid" || File.Exists(model.Text("manifest")))) continue;
            try
            {
                using var source = JsonDocument.Parse(File.ReadAllText(manifest));
                if (source.RootElement.Text("id") != id)
                    throw new InvalidDataException("清单 ID 已改变，请在模型管理中重新添加。");
                if (registered)
                    await RunPipeAsync("model.update", new { id, manifest, portable = true });
                else
                    await RunPipeAsync("model.add", new { manifest, portable = true });
            }
            catch (Exception error) { Log($"恢复模型 {id} · {error.Message}"); }
        }
    }

    private sealed record ModelRow(string Id, string Name, string Scale, string Status, string Tooltip, bool Protected)
    {
        public static ModelRow From(JsonElement model)
        {
            string id = model.Text("id")!;
            string? detail = model.Text("error");
            string state = model.Text("status") switch
            {
                "ready" or "loaded" => "可用",
                "invalid" when detail?.Contains("Missing or unsupported model component", StringComparison.Ordinal) == true
                    || detail?.Contains("No such file or directory", StringComparison.OrdinalIgnoreCase) == true => "文件缺失",
                "invalid" when model.Text("errorCode") is "BACKEND_FAILED" or "CAPABILITY_MISSING" => "检查失败",
                "invalid" => "配置无效",
                _ => "检查失败"
            };
            string? path = model.Text("weightsPath");
            return new ModelRow(id, model.Text("displayName") ?? id, model.Text("variant")?.ToUpperInvariant() ?? "—",
                state, string.Join("\n", new[] { path, detail }.Where(item => !string.IsNullOrEmpty(item))),
                model.Field("protected").ValueKind == JsonValueKind.True);
        }
    }

    private void ModelsClick(object sender, RoutedEventArgs e)
    {
        if (busy || closing || pipe?.IsConnected != true) return;
        var window = new Window
        {
            Owner = this, Title = "模型管理", Width = 680, Height = 360, MinWidth = 420, MinHeight = 240,
            WindowStartupLocation = WindowStartupLocation.CenterOwner, ShowInTaskbar = false,
            FontFamily = FontFamily, FontSize = FontSize, Background = Brushes.White
        };
        var layout = new DockPanel { Margin = new Thickness(12) };
        var top = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 0, 0, 8) };
        var add = new Button { Content = "添加", MinWidth = 76, Margin = new Thickness(0, 0, 8, 0) };
        var edit = new Button { Content = "编辑", MinWidth = 76, Margin = new Thickness(0, 0, 8, 0) };
        var remove = new Button { Content = "删除", MinWidth = 76 };
        top.Children.Add(add);
        top.Children.Add(edit);
        top.Children.Add(remove);
        DockPanel.SetDock(top, Dock.Top);
        layout.Children.Add(top);
        var bottom = new DockPanel { Margin = new Thickness(0, 8, 0, 0) };
        var close = new Button { Content = "关闭", MinWidth = 84, IsCancel = true };
        DockPanel.SetDock(close, Dock.Right);
        bottom.Children.Add(close);
        var status = new TextBlock { VerticalAlignment = VerticalAlignment.Center, TextWrapping = TextWrapping.Wrap };
        bottom.Children.Add(status);
        DockPanel.SetDock(bottom, Dock.Bottom);
        layout.Children.Add(bottom);

        var grid = new DataGrid
        {
            IsReadOnly = true, AutoGenerateColumns = false, SelectionMode = DataGridSelectionMode.Single,
            SelectionUnit = DataGridSelectionUnit.FullRow, CanUserAddRows = false, CanUserDeleteRows = false,
            CanUserReorderColumns = false, CanUserResizeColumns = false, HeadersVisibility = DataGridHeadersVisibility.Column
        };
        var rowStyle = new Style(typeof(DataGridRow));
        var tipStyle = new Style(typeof(ToolTip));
        var tipText = new FrameworkElementFactory(typeof(TextBlock));
        tipText.SetBinding(TextBlock.TextProperty, new Binding("."));
        tipText.SetValue(TextBlock.TextWrappingProperty, TextWrapping.Wrap);
        tipText.SetValue(FrameworkElement.MaxWidthProperty, 540d);
        tipStyle.Setters.Add(new Setter(ContentControl.ContentTemplateProperty, new DataTemplate { VisualTree = tipText }));
        rowStyle.Resources.Add(typeof(ToolTip), tipStyle);
        rowStyle.Setters.Add(new Setter(ToolTipService.ToolTipProperty, new Binding(nameof(ModelRow.Tooltip))));
        rowStyle.Setters.Add(new Setter(ToolTipService.ShowDurationProperty, 30000));
        grid.RowStyle = rowStyle;
        var nameStyle = new Style(typeof(TextBlock));
        nameStyle.Setters.Add(new Setter(TextBlock.TextTrimmingProperty, TextTrimming.CharacterEllipsis));
        nameStyle.Setters.Add(new Setter(TextBlock.TextWrappingProperty, TextWrapping.NoWrap));
        grid.Columns.Add(new DataGridTextColumn
        {
            Header = "模型名称", Binding = new Binding(nameof(ModelRow.Name)), ElementStyle = nameStyle,
            Width = new DataGridLength(1, DataGridLengthUnitType.Star)
        });
        grid.Columns.Add(new DataGridTextColumn { Header = "规模", Binding = new Binding(nameof(ModelRow.Scale)), Width = 80 });
        grid.Columns.Add(new DataGridTextColumn { Header = "状态", Binding = new Binding(nameof(ModelRow.Status)), Width = 110 });
        layout.Children.Add(grid);
        window.Content = layout;

        bool working = true, writing = false, closed = false, refreshed = false;
        void UpdateButtons()
        {
            add.IsEnabled = !working && refreshed && modelEditingSupported && pipe?.IsConnected == true;
            edit.IsEnabled = remove.IsEnabled = add.IsEnabled && grid.SelectedItem is ModelRow;
            close.IsEnabled = !writing;
        }

        void ShowRows(string? selected = null, int adjacent = -1)
        {
            var rows = modelList.Items().Where(item => item.Text("id") is not (null or "mock"))
                .Select(ModelRow.From).ToArray();
            grid.ItemsSource = rows;
            grid.SelectedItem = rows.FirstOrDefault(row => row.Id == selected);
            if (grid.SelectedItem is null && adjacent >= 0 && rows.Length > 0)
                grid.SelectedIndex = Math.Min(adjacent, rows.Length - 1);
            if (grid.SelectedItem is { } item) grid.ScrollIntoView(item);
            status.Text = rows.Length == 0 ? "尚未配置模型" : $"共 {rows.Length} 个模型";
        }

        async Task Reload(string? selected = null, int adjacent = -1, string? saved = null)
        {
            refreshed = false;
            status.Text = "正在检查模型…";
            try
            {
                await RefreshModelsAsync(() => !closed);
                if (closed) return;
                refreshed = true;
                ShowRows(selected, adjacent);
                if (!modelEditingSupported) status.Text += " · 当前 PIPE 不支持此版本的模型管理。";
                if (saved is not null) status.Text += " · " + saved;
            }
            catch (Exception error)
            {
                if (closed) return;
                status.Text = (saved ?? "") + (saved is null ? "" : "，") + "列表刷新失败";
                status.ToolTip = error.Message;
                Log(status.Text + " · " + error.Message);
            }
        }

        async Task Change(bool adding, bool deleting = false, ModelRow? target = null)
        {
            if (!add.IsEnabled || (!adding && target is null)) return;
            if (target?.Protected == true)
            {
                MessageBox.Show(window, "此模型由 PIPE 随包提供，配置受引擎保护。", "模型管理");
                return;
            }
            if (deleting && MessageBox.Show(window,
                $"删除模型“{target!.Name}”？\n仅移除模型配置，不删除模型权重及配套文件。",
                "删除模型", MessageBoxButton.YesNo, MessageBoxImage.Question) != MessageBoxResult.Yes) return;
            working = writing = true;
            UpdateButtons();
            try
            {
                int adjacent = grid.SelectedIndex;
                string? id;
                if (deleting)
                {
                    id = target!.Id;
                    var before = settings;
                    ForgetLegacyModelReference(id, deleted: true);
                    try { await RunPipeAsync("model.remove", new { id }); }
                    catch (PipeException)
                    {
                        if (settings != before) SaveSettings(before);
                        throw;
                    }
                }
                else
                {
                    id = await ConfigureModelAsync(window, target?.Id);
                    if (id is null) return;
                }
                string saved = deleting ? "配置已移除" : "配置已保存";
                try { if (!deleting) ForgetLegacyModelReference(id, deleted: false); }
                catch (Exception error)
                {
                    Log("保存模型偏好失败 · " + error.Message);
                    saved += "（模型偏好保存失败）";
                }
                await Reload(deleting ? null : id, deleting ? adjacent : -1, saved);
            }
            catch (Exception error)
            {
                MessageBox.Show(window, error.Message, "模型管理", MessageBoxButton.OK, MessageBoxImage.Error);
            }
            finally
            {
                working = writing = false;
                UpdateButtons();
            }
        }

        add.Click += async (_, _) => await Change(true);
        edit.Click += async (_, _) => await Change(false, target: grid.SelectedItem as ModelRow);
        remove.Click += async (_, _) => await Change(false, deleting: true, target: grid.SelectedItem as ModelRow);
        grid.MouseDoubleClick += async (_, args) =>
        {
            if (args.ChangedButton == MouseButton.Left && args.OriginalSource is DependencyObject origin &&
                ItemsControl.ContainerFromElement(grid, origin) is DataGridRow { Item: ModelRow row })
                await Change(false, target: row);
        };
        grid.SelectionChanged += (_, _) => UpdateButtons();
        close.Click += (_, _) => window.Close();
        window.Closing += (_, args) => args.Cancel = writing;
        window.Closed += (_, _) => closed = true;
        window.Loaded += async (_, _) =>
        {
            await Reload();
            working = false;
            if (!closed) UpdateButtons();
        };
        ShowRows();
        UpdateButtons();
        window.ShowDialog();
    }

    private void ForgetLegacyModelReference(string id, bool deleted)
    {
        var defaults = deleted && settings.DefaultModel == id ? null : settings.DefaultModel;
        var references = settings.PortableManifests is { } previous ? new Dictionary<string, string>(previous) : null;
        if (references?.Remove(id) == true || defaults != settings.DefaultModel)
        {
            var updated = settings with { DefaultModel = defaults, PortableManifests = references };
            SaveSettings(updated);
        }
    }

    private async Task<string?> ConfigureModelAsync(Window owner, string? id)
    {
        JsonObject? draft = null;
        string? sourceDirectory = null;
        if (id is not null)
        {
            var result = await RunPipeAsync("model.config", new { id });
            draft = JsonNode.Parse(result.Field("manifest").GetRawText())!.AsObject();
            sourceDirectory = result.Text("manifestDirectory")!;
        }

        string? savedId = null;
        FormDialog dialog = null!;
        var name = new TextBox();
        var fields = new StackPanel();
        var fileInputs = new Dictionary<string, TextBox>();
        var adapters = new List<(JsonObject Data, TextBox File, TextBox Scale)>();
        var defaultsInputs = new List<(string Key, TextBox Input, string Initial, Type Type)>();
        ComboBox? layoutInput = null;
        bool supportsAdapters = id is not null;
        string? inferredVariant = id is null ? null : FindModel(id).Text("variant");
        var formMessage = new TextBlock { TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 8) };

        dialog = new FormDialog(owner, id is null ? "添加模型" : "编辑模型", width: 580, apply: async () =>
        {
            if (draft is null) throw new InvalidDataException("请选择主权重文件。");
            if (string.IsNullOrWhiteSpace(name.Text)) throw new InvalidDataException("请输入模型名称。");
            var candidate = draft.DeepClone().AsObject();
            string candidateId = id ?? candidate["id"]!.GetValue<string>();
            candidate["id"] = candidateId;
            candidate["displayName"] = name.Text.Trim();
            var directory = paths.PrepareModelManifests();
            var files = candidate["files"]!.AsObject();
            foreach (var (role, input) in fileInputs)
                files[role] = StoredPath(input.Text, directory);
            if (candidate["backend"]?.GetValue<string>() == "stable-diffusion.cpp")
            {
                var primary = files["diffusionModel"] ?? files["model"];
                candidate["format"] = Path.GetExtension(primary!.GetValue<string>()).TrimStart('.').ToLowerInvariant();
            }
            else if (layoutInput?.SelectedItem is string layout && layout != (candidate["options"]?["layout"]?.GetValue<string>() ?? "NCHW"))
            {
                candidate["options"] ??= new JsonObject();
                candidate["options"]!["layout"] = layout;
            }
            foreach (var (key, input, initial, type) in defaultsInputs)
            {
                if (input.Text == initial) continue;
                candidate["defaults"] ??= new JsonObject();
                if (string.IsNullOrWhiteSpace(input.Text)) candidate["defaults"]!.AsObject().Remove(key);
                else candidate["defaults"]![key] = ParseModelDefault(input.Text, type);
            }
            if (adapters.Count > 0)
            {
                var entries = new JsonArray();
                foreach (var (data, file, scale) in adapters)
                {
                    if (string.IsNullOrWhiteSpace(file.Text)) continue;
                    var adapter = data.DeepClone().AsObject();
                    adapter["path"] = StoredPath(file.Text, directory);
                    if (adapter["baseVariant"] is null)
                        adapter["baseVariant"] = candidate["variant"]?.GetValue<string>() ?? inferredVariant
                            ?? throw new InvalidDataException("无法识别 LoRA 对应的模型规模。请先修复主权重或配套组件。");
                    if (scale.Text != ModelNumber(data["scale"], "1"))
                        adapter["scale"] = ParseModelDefault(scale.Text, typeof(double));
                    entries.Add(adapter);
                }
                if (entries.Count > 0 || candidate.ContainsKey("adapters")) candidate["adapters"] = entries;
            }
            string manifest = Path.Combine(directory, candidateId + "-" + Guid.NewGuid().ToString("N") + ".json");
            AppPaths.SaveJson(manifest, candidate);
            try
            {
                if (id is null) await RunPipeAsync("model.add", new { manifest, portable = true });
                else await RunPipeAsync("model.update", new { id, manifest, portable = true });
            }
            catch (PipeException)
            {
                File.Delete(manifest);
                throw;
            }
            catch (Exception error)
            {
                throw new IOException("无法确认保存结果，请关闭窗口并在引擎重连后检查模型列表。 " + error.Message, error);
            }
            savedId = candidateId;
        });

        var primaryPicker = new Button { Content = "选择主权重…", HorizontalAlignment = HorizontalAlignment.Left };
        var onnxProfile = new ComboBox { ItemsSource = new[] { "RGB 修复", "抠图与分割" }, SelectedIndex = 0 };
        if (id is null) dialog.Body.Children.Add(primaryPicker);
        dialog.Body.Children.Add(formMessage);
        dialog.Body.Children.Add(fields);

        void ShowFields()
        {
            fields.Children.Clear();
            fileInputs.Clear();
            adapters.Clear();
            defaultsInputs.Clear();
            layoutInput = null;
            if (draft is null) return;
            string? variant = draft["variant"]?.GetValue<string>() ?? inferredVariant;
            bool onnx = draft["backend"]?.GetValue<string>() == "onnx";
            var files = draft["files"]!.AsObject();
            bool flux = files.ContainsKey("diffusionModel");
            string primary = flux ? "diffusionModel" : "model";
            fields.Children.Add(new TextBlock { Text = "模型名称" });
            name = new TextBox { Text = draft["displayName"]?.GetValue<string>() ?? draft["id"]!.GetValue<string>(),
                Margin = new Thickness(0, 3, 0, 8) };
            fields.Children.Add(name);
            fileInputs[primary] = AddModelPath(dialog, fields, "主权重", Absolute(files[primary]),
                onnx ? "ONNX|*.onnx" : "模型权重|*.gguf;*.safetensors", readOnly: id is null);
            if (flux)
            {
                fileInputs["textEncoder"] = AddModelPath(dialog, fields,
                    variant switch { "9b" => "Qwen3 8B 文本编码器", "4b" => "Qwen3 4B 文本编码器",
                        _ => "Qwen3 文本编码器" }, Absolute(files["textEncoder"]));
                fileInputs["vae"] = AddModelPath(dialog, fields, "FLUX.2 VAE", Absolute(files["vae"]));
            }
            var advanced = new StackPanel { Margin = new Thickness(0, 5, 0, 0) };
            fields.Children.Add(new Expander { Header = "高级参数", Content = advanced, Margin = new Thickness(0, 8, 0, 0) });
            if (onnx)
            {
                if (id is null)
                {
                    fields.Children.Insert(0, onnxProfile);
                    fields.Children.Insert(0, new TextBlock { Text = "ONNX 用途" });
                }
                advanced.Children.Add(new TextBlock { Text = "张量布局" });
                layoutInput = new ComboBox { ItemsSource = new[] { "NCHW", "NHWC" },
                    SelectedItem = draft["options"]?["layout"]?.GetValue<string>() ?? "NCHW" };
                advanced.Children.Add(layoutInput);
                return;
            }
            fileInputs["executable"] = AddModelPath(dialog, advanced, "sd-cli 程序", Absolute(files["executable"]),
                "可执行文件|*.exe");
            if (flux && supportsAdapters)
            {
                var existing = draft["adapters"] as JsonArray ?? [];
                foreach (var entry in existing.OfType<JsonObject>().Append(new JsonObject()))
                {
                    var adapter = AddModelPath(dialog, advanced, "LoRA（可选）", Absolute(entry["path"]), "Safetensors|*.safetensors");
                    var scale = AddModelValue(advanced, "LoRA 权重", ModelNumber(entry["scale"], "1"));
                    adapters.Add((entry, adapter, scale));
                }
            }
            var parameters = new (string Key, string Label, Type Type)[]
            {
                ("steps", "步数", typeof(int)), ("guidanceScale", "引导系数", typeof(double)),
                ("sampler", "采样器", typeof(string)), ("seed", "随机种子", typeof(long)),
                ("width", "默认宽度", typeof(int)), ("height", "默认高度", typeof(int)),
                ("strength", "重绘强度", typeof(double)), ("negativePrompt", "负面提示词", typeof(string)),
                ("device", "设备", typeof(string)), ("allowCpuOffload", "允许 CPU 卸载（true / false）", typeof(bool))
            };
            foreach (var (key, label, type) in parameters)
            {
                if (flux && (key is "strength" or "negativePrompt") && draft["defaults"]?[key] is null) continue;
                string value = ModelNumber(draft["defaults"]?[key], "");
                defaultsInputs.Add((key, AddModelValue(advanced, label, value), value, type));
            }
        }

        string Absolute(JsonNode? value)
        {
            var file = value?.GetValue<string>() ?? "";
            return file.Length == 0 || sourceDirectory is null ? file : Path.GetFullPath(file, sourceDirectory);
        }

        bool inspecting = false;
        dialog.Closing += (_, args) => { if (inspecting) args.Cancel = true; };
        primaryPicker.Click += async (_, _) =>
        {
            var picker = new OpenFileDialog { Title = "选择主权重", Filter = "模型权重|*.gguf;*.safetensors;*.onnx",
                CheckFileExists = true };
            if (picker.ShowDialog(dialog) != true) return;
            inspecting = true;
            primaryPicker.IsEnabled = dialog.Accept.IsEnabled = fields.IsEnabled = false;
            formMessage.Text = "正在识别模型…";
            try
            {
                var inspected = await RunPipeAsync("model.inspect_file", new { input = picker.FileName, configure = true });
                draft = JsonNode.Parse(inspected.Field("manifest").GetRawText())!.AsObject();
                supportsAdapters = inspected.Field("supportsAdapters").ValueKind == JsonValueKind.True;
                if (draft["backend"]?.GetValue<string>() == "onnx")
                    draft["profile"] = onnxProfile.SelectedIndex == 0 ? "rgb" : "matte";
                ShowFields();
                formMessage.Text = "";
            }
            catch (Exception error) { formMessage.Text = error.Message; }
            finally
            {
                inspecting = false;
                primaryPicker.IsEnabled = fields.IsEnabled = true;
                dialog.Accept.IsEnabled = draft is not null;
            }
        };
        onnxProfile.SelectionChanged += (_, _) =>
        {
            if (draft?["backend"]?.GetValue<string>() == "onnx")
                draft["profile"] = onnxProfile.SelectedIndex == 0 ? "rgb" : "matte";
        };
        ShowFields();
        dialog.Accept.IsEnabled = draft is not null;
        return dialog.ShowDialog() == true ? savedId : null;
    }

    private string StoredPath(string value, string directory)
    {
        if (!Path.IsPathFullyQualified(value))
            throw new InvalidDataException("请选择有效的本地文件。");
        var absolute = Path.GetFullPath(value);
        var relative = Path.GetRelativePath(paths.Root, absolute);
        return !Path.IsPathRooted(relative) && relative != ".." &&
            !relative.StartsWith(".." + Path.DirectorySeparatorChar, StringComparison.Ordinal)
            ? Path.GetRelativePath(directory, absolute) : absolute;
    }

    private static string ModelNumber(JsonNode? value, string fallback) =>
        value?.GetValueKind() == JsonValueKind.Number
            ? value.ToJsonString().Replace(".", CultureInfo.CurrentCulture.NumberFormat.NumberDecimalSeparator)
            : value?.ToString() ?? fallback;

    private static JsonNode ParseModelDefault(string value, Type type)
    {
        if (type == typeof(string)) return JsonValue.Create(value)!;
        if (type == typeof(int) && int.TryParse(value, out int integer)) return JsonValue.Create(integer)!;
        if (type == typeof(long) && long.TryParse(value, out long seed)) return JsonValue.Create(seed)!;
        if (type == typeof(bool) && bool.TryParse(value, out var boolean)) return JsonValue.Create(boolean)!;
        if (type == typeof(double) && double.TryParse(value, NumberStyles.Float, CultureInfo.CurrentCulture, out var number)
            && double.IsFinite(number)) return JsonValue.Create(number)!;
        throw new InvalidDataException($"推理参数的值无效：{value}");
    }

    private static TextBox AddModelValue(Panel panel, string label, string value)
    {
        panel.Children.Add(new TextBlock { Text = label });
        var input = new TextBox { Text = value, MinHeight = 27, Margin = new Thickness(0, 3, 0, 8) };
        panel.Children.Add(input);
        return input;
    }

    private static TextBox AddModelPath(Window owner, Panel panel, string label, string value,
        string filter = "模型组件|*.gguf;*.safetensors", bool readOnly = false)
    {
        var input = AddModelValue(panel, label, value);
        input.IsReadOnly = readOnly;
        if (readOnly) return input;
        var browse = new Button { Content = "浏览…", HorizontalAlignment = HorizontalAlignment.Left,
            Margin = new Thickness(0, 0, 0, 8) };
        browse.Click += (_, _) =>
        {
            var picker = new OpenFileDialog { Title = label, Filter = filter, CheckFileExists = true };
            if (picker.ShowDialog(owner) == true) input.Text = picker.FileName;
        };
        panel.Children.Add(browse);
        return input;
    }
}

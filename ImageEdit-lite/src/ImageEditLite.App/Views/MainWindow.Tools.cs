using System.Globalization;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using ImageEditLite.Core.Contracts;
using ImageEditLite.Infrastructure.Pipe;

namespace ImageEditLite.App.Views;

public partial class MainWindow
{
    private static readonly Dictionary<string, string> ParameterLabels = new()
    {
        ["amount"] = "强度", ["radius"] = "半径（像素）", ["threshold"] = "阈值",
        ["factor"] = "系数", ["method"] = "方法", ["red"] = "红色增益", ["green"] = "绿色增益",
        ["blue"] = "蓝色增益", ["strength"] = "强度", ["blockSize"] = "区块边长（像素）"
    };
    private readonly Dictionary<string, (FrameworkElement Input, JsonElement Spec)> toolInputs = new();

    private void TraditionalChanged(object sender, SelectionChangedEventArgs e) => BuildToolParameters();

    private void BuildToolParameters()
    {
        if (TraditionalParameters is null) return;
        TraditionalParameters.Children.Clear();
        toolInputs.Clear();
        if (TraditionalChoice.SelectedItem is not Tool tool || !toolSpecs.TryGetValue(tool.Id, out var spec))
        {
            RefreshControls();
            return;
        }
        foreach (var property in spec.Field("schema").Field("properties").EnumerateObject())
        {
            var key = property.Name;
            var field = property.Value;
            string label = ParameterLabels.GetValueOrDefault(key, key);
            var choices = field.Field("enum").Items().Select(item => item.ToString()).ToArray();
            FrameworkElement input;
            if (choices.Length > 0)
            {
                var combo = new ComboBox { ItemsSource = choices, SelectedItem = field.Field("default").ToString() };
                combo.SelectionChanged += (_, _) => RefreshControls();
                input = combo;
            }
            else
            {
                label += $"（{field.Field("minimum")}–{field.Field("maximum")}）";
                double initial = field.Field("default").GetDouble();
                var text = new TextBox { Text = initial.ToString(CultureInfo.CurrentCulture),
                    Margin = new Thickness(0, 4, 0, 8) };
                text.TextChanged += (_, _) => RefreshControls();
                input = text;
            }
            TraditionalParameters.Children.Add(new TextBlock { Text = label });
            TraditionalParameters.Children.Add(input);
            if (key is ("amount" or "strength" or "factor") && input is TextBox numeric)
            {
                var slider = new Slider
                {
                    Minimum = field.Field("minimum").GetDouble(), Maximum = field.Field("maximum").GetDouble(),
                    Value = field.Field("default").GetDouble(), Margin = new Thickness(0, 0, 0, 8),
                    SmallChange = 0.1, LargeChange = 1,
                    AutoToolTipPlacement = System.Windows.Controls.Primitives.AutoToolTipPlacement.TopLeft,
                    AutoToolTipPrecision = 2
                };
                bool updating = false;
                slider.ValueChanged += (_, _) =>
                {
                    if (updating) return;
                    updating = true;
                    numeric.Text = slider.Value.ToString("0.##", CultureInfo.CurrentCulture);
                    updating = false;
                };
                numeric.TextChanged += (_, _) =>
                {
                    if (updating || !double.TryParse(numeric.Text, out double value) || !double.IsFinite(value)) return;
                    updating = true;
                    slider.Value = value;
                    updating = false;
                };
                TraditionalParameters.Children.Add(slider);
            }
            toolInputs.Add(key, (input, field));
        }
        if (tool.Id == "crop")
            TraditionalParameters.Children.Add(new TextBlock { Text = "用矩形选区指定裁剪范围。", TextWrapping = TextWrapping.Wrap });
        RefreshControls();
    }

    private bool TryToolParameters(out Dictionary<string, object> values)
    {
        values = new();
        foreach (var (key, item) in toolInputs)
        {
            if (item.Input is ComboBox { SelectedItem: string choice })
            {
                values[key] = choice;
                continue;
            }
            if (item.Input is not TextBox text) return false;
            if (!double.TryParse(text.Text, NumberStyles.Float, CultureInfo.CurrentCulture, out double number) ||
                !double.IsFinite(number) || number < item.Spec.Field("minimum").GetDouble() ||
                number > item.Spec.Field("maximum").GetDouble()) return false;
            if (item.Spec.Text("type") == "integer")
            {
                if (number != Math.Truncate(number)) return false;
                values[key] = (int)number;
            }
            else values[key] = number;
        }
        return true;
    }

    private void ToolTabChanged(object sender, SelectionChangedEventArgs e)
    {
        if (ReferenceEquals(sender, e.Source)) RefreshControls();
    }
    private void AiChanged(object sender, SelectionChangedEventArgs e) => UpdateAiChoices();
    private void AiModelChanged(object sender, SelectionChangedEventArgs e) => RefreshControls();
    private void AiCompositionChanged(object sender, SelectionChangedEventArgs e) => RefreshControls();

    private void PromptChanged(object sender, TextChangedEventArgs e) => RefreshControls();

    private void UpdateAiChoices()
    {
        if (AiModel is null || AiHint is null) return;
        var previous = AiModel.SelectedValue as string;
        var tool = AiChoice.SelectedItem as Tool;
        string[] ids = tool is null ? [] : aiModels.Field(tool.Id).Items()
            .Select(item => item.GetString()).OfType<string>().Where(id => id != "mock").ToArray();
        var preferred = previous ?? settings.DefaultModel;
        if (preferred is not null && FindModel(preferred).Text("status") == "invalid")
            ids = [preferred, .. ids];
        AiModel.ItemsSource = ids.Select(id => new AiModelOption(id, ModelLabel(FindModel(id)))).ToArray();
        AiModel.SelectedValue = ids.Contains(previous) ? previous : ids.Contains(settings.DefaultModel)
            ? settings.DefaultModel : ids.FirstOrDefault();
        Prompt.Visibility = PromptLabel.Visibility = tool?.Id == "custom" ? Visibility.Visible : Visibility.Collapsed;
        RefreshControls();
    }

    private void RefreshAiHint()
    {
        if (AiPreserveStyle is not null)
            AiPreserveStyle.IsEnabled = AiModel.SelectedValue is string id &&
                FindModel(id).Text("backend") == "stable-diffusion.cpp";
        var colorSpace = image?.Metadata.Text("colorSpace");
        AiHint.Text = AiModel.SelectedValue is not string ? "尚无支持此操作的可用模型。"
            : colorSpace is "b-w" or "grey16"
                ? "灰度图可直接编辑，成功后此版本将使用 RGB 色彩。"
                : "按原像素推理，必要时补边。编辑可撤销。";
        if (AiModel.SelectedValue is string selected && FindModel(selected).Text("error") is { } error)
            AiHint.Text = $"所选模型不可用。{error}";
    }

    private JsonElement FindModel(string id) =>
        modelList.Items().FirstOrDefault(value => value.Text("id") == id);

    private sealed record AiModelOption(string Id, string Label);

    private static string ModelLabel(JsonElement model)
    {
        var label = model.Text("displayName") ?? model.Text("id") ?? "";
        var variant = model.Text("variant")?.ToUpperInvariant();
        if (variant is not null && !label.Contains(variant, StringComparison.OrdinalIgnoreCase))
            label = $"{label} · {variant}";
        return $"{label} · {model.Text("backend") ?? "未知后端"}";
    }

    private string? ToolUnavailable()
    {
        if (image is not { } session) return null;
        if (ToolTabs.SelectedIndex == 1)
        {
            if (Viewport.RegionType != "full" && !TryAiPadding(out _)) return "请输入非负外扩值，像素单位须为整数。";
            if (AiModel.SelectedValue is not string modelId) return "请先配置支持该操作的模型。";
            if (FindModel(modelId).Text("status") == "invalid") return "请选择可用模型。";
            if (AiChoice.SelectedItem is Tool { Id: "custom" } && string.IsNullOrWhiteSpace(Prompt.Text))
                return "请输入编辑指令。";
            return null;
        }
        if (TraditionalChoice.SelectedItem is not Tool tool || !toolSpecs.TryGetValue(tool.Id, out var spec))
            return "PIPE 未提供可用的传统工具。";
        if (!spec.Field("regions").Items().Any(item => item.GetString() == Viewport.RegionType))
            return "当前工具不支持这种选区。";
        if (!spec.Field("bitDepths").Items().Any(item => item.GetInt32() == session.BitDepth))
            return $"当前工具不支持 {session.BitDepth} 位图像。";
        if (!TryToolParameters(out var values)) return "请填写范围内的工具参数。";
        if (values.GetValueOrDefault("method") is string method &&
            spec.Field("methodBitDepths").Field(method) is { ValueKind: JsonValueKind.Array } bits &&
            !bits.Items().Any(item => item.GetInt32() == session.BitDepth))
            return "此处理方法不支持当前图像位深。";
        return null;
    }

    private async void ApplyClick(object sender, RoutedEventArgs e)
    {
        if (busy || image is not { } session || !Viewport.SelectionReady || ToolUnavailable() is not null) return;
        var region = Viewport.Region();
        if (ToolTabs.SelectedIndex == 1)
        {
            await RunAiAsync(session, region);
            return;
        }
        if (TraditionalChoice.SelectedItem is not Tool tool || !TryToolParameters(out var values)) return;
        if (tool.Id == "crop")
        {
            var size = Viewport.RegionDimensions();
            if (size == (session.Width, session.Height))
            {
                Log("选区覆盖整幅图像，尺寸无变化。");
                return;
            }
            if (MessageBox.Show(this, $"裁剪为 {size.Width} × {size.Height} px？", "裁剪",
                MessageBoxButton.OKCancel, MessageBoxImage.Question) != MessageBoxResult.OK) return;
        }
        await ApplyTraditionalAsync(session, tool.Id, region, values, tool.Label);
    }

    private Task<bool> ApplyTraditionalAsync(ImageEditLite.Core.Models.ImageSession session, string tool,
        object region, object values, string label = "传统编辑") =>
        RunUiAsync(label, async () =>
        {
            var state = await RunPipeAsync("edit.run", new { operation = tool, region, parameters = values }, session);
            await CommitEditAsync(session, state, reset: tool == "crop");
        });

    private bool TryAiPadding(out object padding)
    {
        padding = 0;
        if (AiPaddingUnit.SelectedIndex == 0)
        {
            if (!int.TryParse(AiPadding.Text, out int pixels) || pixels < 0) return false;
            padding = pixels;
            return true;
        }
        if (!double.TryParse(AiPadding.Text, NumberStyles.Float, CultureInfo.CurrentCulture, out double percent)
            || !double.IsFinite(percent) || percent < 0) return false;
        padding = percent;
        return true;
    }

    private async Task RunAiAsync(ImageEditLite.Core.Models.ImageSession session, object region)
    {
        if (AiChoice.SelectedItem is not Tool tool || AiModel.SelectedValue is not string modelId) return;
        string? backend = FindModel(modelId).Text("backend");
        var size = Viewport.RegionDimensions();
        int maximum = backend == "stable-diffusion.cpp" ? 2048 : 4096;
        if (size.Width > maximum || size.Height > maximum)
        {
            MessageBox.Show(this, $"当前模型在原像素尺寸下最多处理 {maximum} × {maximum} px。请缩小选区。",
                tool.Label);
            return;
        }
        object padding = 0;
        if (Viewport.RegionType != "full" && !TryAiPadding(out padding)) return;
        bool enableEcc = AiEcc.IsChecked == true;
        var parameters = new Dictionary<string, object>
        {
            ["operation"] = tool.Id, ["modelId"] = modelId, ["region"] = region,
            ["preserveOriginalStyle"] = AiPreserveStyle.IsChecked == true,
            ["composition"] = new
            {
                preserveOutside = true, contextPadding = padding,
                contextPaddingUnit = AiPaddingUnit.SelectedIndex == 0 ? "px" : "percent",
                alignment = enableEcc ? "auto" : "none",
                enableFeather = AiFeather.IsChecked == true
            }
        };
        if (tool.Id == "custom") parameters["prompt"] = Prompt.Text.Trim();
        if (backend == "stable-diffusion.cpp")
        {
            if (tool.Id != "custom")
                parameters["prompt"] = tool.Id switch
                {
                    "restore" => "Restore the damaged area. Repair scratches and stains while retaining the original details, composition and colors.",
                    "remove_watermark" => "Remove the watermark within the selected area and reconstruct the underlying details.",
                    _ => ""
                };
        }

        await RunUiAsync(tool.Label, async () =>
        {
            JsonElement state;
            try
            {
                state = await RunPipeAsync("ai.run", parameters, session);
            }
            catch (PipeException error) when (enableEcc && error.Code == "AI_ALIGNMENT_FAILED" && error.Retryable)
            {
                phase = "首次配准未通过，正在重新生成";
                progress = null;
                taskId = null;
                Log(phase);
                state = await RunPipeAsync("ai.run", parameters, session);
            }
            await CommitEditAsync(session, state);
            if (state.Field("inference") is { ValueKind: JsonValueKind.Object } metrics)
                ModelMetrics.Text = FormatMetrics(metrics);
        });
    }

}

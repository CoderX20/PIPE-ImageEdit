using System.Globalization;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using ImageEditLite.Core.Contracts;

namespace ImageEditLite.App.Controls;

public sealed class HardwareDashboard : ScrollViewer
{
    private readonly WrapPanel cards = new();
    private readonly TextBlock status = new() { Margin = new Thickness(4, 5, 0, 0) };
    private readonly Dictionary<string, MetricCard> metrics = new();

    public HardwareDashboard()
    {
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto;
        HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled;
        var layout = new StackPanel();
        layout.Children.Add(status);
        layout.Children.Add(cards);
        Content = layout;
        Reset("采集已关闭");
    }

    public void Reset(string message)
    {
        metrics.Clear();
        cards.Children.Clear();
        status.Text = message;
    }

    public void ShowSample(JsonElement sample)
    {
        status.Text = "最近采样 · 每张图最多显示 60 个样本";
        var cpu = sample.Field("cpu");
        Plot("cpu", "系统 CPU", Number(cpu, "usagePercent"), "%", 100);
        PlotMemory("ram", "系统内存", sample.Field("memory"), "usedBytes", "totalBytes");

        var gpus = sample.Field("gpus").Items().ToArray();
        if (gpus.Length == 0) Plot("gpu-missing", "GPU · 无可用读数", null, "%", 100);
        foreach (var device in gpus)
        {
            int index = device.Integer("index");
            string name = device.Text("name") ?? $"GPU {index}";
            Plot($"gpu-{index}", $"GPU {index} 使用率", Number(device, "usagePercent"), "%", 100, name);
            PlotMemory($"vram-{index}", $"GPU {index} 显存", device, "vramUsedBytes", "vramTotalBytes", name);
            Plot($"temperature-{index}", $"GPU {index} 温度", Number(device, "temperatureC"), "°C", 100, name);
            Plot($"power-{index}", $"GPU {index} 功耗", Number(device, "powerWatts"), "W", tooltip: name);
        }

        var process = sample.Field("process");
        Plot("process-cpu", "PIPE 进程 CPU", Number(process, "cpuPercent"), "%",
            (Number(cpu, "logicalCores") ?? 1) * 100, "100% 等于一个逻辑核心");
        Plot("process-ram", "PIPE 进程内存", MiB(process, "rssBytes"), "MiB");
        var workers = process.Field("children").Items().ToArray();
        Plot("worker-ram", $"子进程内存 · {workers.Length} 个",
            workers.Sum(row => MiB(row, "rssBytes") ?? 0), "MiB");
        var disk = sample.Field("disk");
        Plot("read", "磁盘读取", MiB(disk, "readBytesPerSecond"), "MiB/s");
        Plot("write", "磁盘写入", MiB(disk, "writeBytesPerSecond"), "MiB/s");
        var workspace = sample.Field("workspace");
        Plot("workspace", "工作区占用", MiB(workspace, "usedBytes"), "MiB");
        Plot("disk-free", "磁盘可用空间", Number(workspace, "freeBytes") / 1073741824, "GiB");
    }

    private void PlotMemory(string key, string name, JsonElement value, string usedKey, string totalKey,
        string? tooltip = null)
    {
        double? used = MiB(value, usedKey), total = MiB(value, totalKey);
        Plot(key, name, used, "MiB", total, tooltip, total is > 0 && used.HasValue
            ? $"{Format(used.Value)} / {Format(total.Value)} MiB" : null);
    }

    private void Plot(string key, string name, double? value, string unit, double? maximum = null,
        string? tooltip = null, string? caption = null)
    {
        if (!metrics.TryGetValue(key, out var card))
        {
            card = new MetricCard();
            metrics.Add(key, card);
            cards.Children.Add(card);
        }
        card.Update(name, value, unit, maximum, tooltip, caption);
    }

    private static double? Number(JsonElement value, string key) =>
        value.Field(key) is { ValueKind: JsonValueKind.Number } data && data.TryGetDouble(out var number)
            && double.IsFinite(number) ? number : null;

    private static double? MiB(JsonElement value, string key) => Number(value, key) / 1048576;
    private static string Format(double value) => value.ToString("0.##", CultureInfo.CurrentCulture);

    private sealed class MetricCard : Border
    {
        private readonly TextBlock name = new() { Foreground = Brushes.SlateGray, TextTrimming = TextTrimming.CharacterEllipsis };
        private readonly TextBlock reading = new() { FontSize = 14, FontWeight = FontWeights.SemiBold };
        private readonly Trend trend = new();
        public MetricCard()
        {
            Width = 192;
            Margin = new Thickness(3);
            Padding = new Thickness(8, 5, 8, 6);
            CornerRadius = new CornerRadius(4);
            BorderThickness = new Thickness(1);
            BorderBrush = Brushes.LightSteelBlue;
            Background = Brushes.WhiteSmoke;
            var stack = new StackPanel();
            stack.Children.Add(name);
            stack.Children.Add(reading);
            stack.Children.Add(trend);
            Child = stack;
        }

        public void Update(string title, double? value, string unit, double? maximum, string? tooltip, string? caption)
        {
            name.Text = title;
            reading.Text = caption ?? (value.HasValue ? $"{Format(value.Value)} {unit}" : "暂无数据");
            ToolTip = tooltip ?? title;
            trend.AddSample(value, maximum);
        }
    }

    private sealed class Trend : FrameworkElement
    {
        private static readonly Pen Baseline = new(Brushes.LightSteelBlue, 1);
        private static readonly Pen Trace = new(Brushes.RoyalBlue, 1.5);
        private readonly Queue<double?> values = new();
        private double? maximum;

        public Trend() => Height = 25;

        public void AddSample(double? value, double? max)
        {
            maximum = max > 0 ? max : null;
            if (values.Count == 60) values.Dequeue();
            values.Enqueue(value);
            InvalidateVisual();
        }

        protected override void OnRender(DrawingContext context)
        {
            double w = ActualWidth, h = ActualHeight;
            if (w < 2 || h < 2) return;
            context.DrawLine(Baseline, new Point(0, h - 1), new Point(w, h - 1));
            double top = maximum ?? Math.Max(1, values.Max() ?? 0);
            double x = 0, interval = w / 59;
            Point? previous = null;
            foreach (var sample in values)
            {
                if (sample is double y)
                {
                    var point = new Point(x, (1 - Math.Clamp(y / top, 0, 1)) * (h - 2) + 1);
                    if (previous is Point last) context.DrawLine(Trace, last, point);
                    else context.DrawEllipse(Brushes.RoyalBlue, null, point, 1.4, 1.4);
                    previous = point;
                }
                else previous = null;
                x += interval;
            }
        }
    }
}

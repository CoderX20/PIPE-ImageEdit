using System.ComponentModel;
using System.Windows;
using System.Windows.Controls;

namespace ImageEditLite.App.Views;

internal sealed record TraditionalTool(string Id, string Label, string English, string[] Categories,
    string Description, string Keywords);

internal static class ToolRegistry
{
    public static IReadOnlyList<TraditionalTool> Tools { get; } =
    [
        new("color_balance", "基础色彩调整", "RGB Color Balance", ["色彩调整"], "分别调整红、绿、蓝增益。", "色彩平衡 增益"),
        new("color_lab_match", "Lab 色彩空间匹配", "Lab Color Matching", ["色彩调整"], "分别匹配亮度及两个色彩通道。", "色偏 老照片"),
        new("color_statistics_match", "局部均值与标准差匹配", "Local Mean and Standard Deviation", ["色彩调整"], "按参考区域的均值和标准差调整色彩。", "亮度 对比 扫描"),
        new("color_robust_linear", "鲁棒线性色彩映射", "Robust Linear Color Mapping", ["色彩调整"], "根据 AI 编辑上下文的配对像素拟合增益和偏移。", "AI 配准 离群"),
        new("color_histogram_match", "直方图匹配", "Histogram Matching", ["色彩调整"], "匹配亮度分布，也可逐一匹配 RGB 通道。", "纸张 水墨 灰度"),
        new("sharpen", "边缘锐化", "Sharpen", ["图像增强"], "增强选区中的边缘。", "清晰 细节"),
        new("contrast", "对比度", "Contrast", ["图像增强"], "调整选区内的对比度。", "CLAHE"),
        new("denoise", "降噪", "Denoise", ["图像降噪"], "减弱选区中的噪点。", "滤波 平滑"),
        new("crop", "裁剪", "Crop", ["几何处理"], "按矩形选区裁剪图像。", "尺寸"),
        new("mosaic", "马赛克", "Mosaic", ["其他处理"], "将选区处理成色块。", "像素化")
    ];
}

internal sealed class ToolTreeNode(string id, string label, TraditionalTool? tool = null) : INotifyPropertyChanged
{
    public string Id { get; } = id;
    public string Label { get; } = label;
    public TraditionalTool? Tool { get; } = tool;
    public string Description => Tool?.Description ?? Label;
    public List<ToolTreeNode> Children { get; } = [];
    private bool expanded, selected;

    public bool IsExpanded
    {
        get => expanded;
        set { expanded = value; PropertyChanged?.Invoke(this, new(nameof(IsExpanded))); }
    }
    public bool IsSelected
    {
        get => selected;
        set { selected = value; PropertyChanged?.Invoke(this, new(nameof(IsSelected))); }
    }
    public event PropertyChangedEventHandler? PropertyChanged;

    public static List<ToolTreeNode> Build(IEnumerable<TraditionalTool> tools)
    {
        var ids = new HashSet<string>(StringComparer.Ordinal);
        var roots = new List<ToolTreeNode>();
        foreach (var tool in tools)
        {
            if (!ids.Add(tool.Id)) throw new InvalidOperationException($"重复的工具标识 {tool.Id}");
            var siblings = roots;
            string path = "category";
            foreach (string category in tool.Categories)
            {
                path += $"/{category}";
                var group = siblings.Find(node => node.Id == path);
                if (group is null)
                {
                    group = new ToolTreeNode(path, category) { IsExpanded = category is "色彩调整" or "图像增强" };
                    siblings.Add(group);
                }
                siblings = group.Children;
            }
            siblings.Add(new ToolTreeNode(tool.Id, tool.Label, tool));
        }
        return roots;
    }

    public ToolTreeNode? Filter(string query, bool ancestorMatched = false)
    {
        string searchable = Tool is null ? Label : $"{Label} {Tool.English} {Tool.Keywords} {Tool.Id}";
        bool matches = ancestorMatched || searchable.Contains(query, StringComparison.OrdinalIgnoreCase);
        var visible = Children.Select(child => child.Filter(query, matches)).OfType<ToolTreeNode>().ToArray();
        if (!matches && visible.Length == 0) return null;
        var copy = new ToolTreeNode(Id, Label, Tool) { IsExpanded = visible.Length != 0 };
        copy.Children.AddRange(visible);
        return copy;
    }

    public IEnumerable<ToolTreeNode> Walk()
    {
        yield return this;
        foreach (var node in Children.SelectMany(child => child.Walk()))
            yield return node;
    }
}

public partial class MainWindow
{
    private readonly List<ToolTreeNode> toolRoots = ToolTreeNode.Build(ToolRegistry.Tools);
    private IReadOnlyList<ToolTreeNode> displayedRoots = [];
    private TraditionalTool? activeTool = ToolRegistry.Tools.First(tool => tool.Id == "sharpen");
    private bool projectingTools;

    private bool ToolSelectionVisible => activeTool is { } tool &&
        ToolTree?.SelectedItem is ToolTreeNode { Tool: { } selected } && selected.Id == tool.Id &&
        displayedRoots.Any(root => Visible(root, tool.Id));

    private static bool Visible(ToolTreeNode node, string id) =>
        node.Tool?.Id == id || node.IsExpanded && node.Children.Any(child => Visible(child, id));

    private void ToolSearchChanged(object sender, TextChangedEventArgs e) => UpdateToolTree();

    private void UpdateToolTree()
    {
        if (ToolTree is null || ToolTreeStatus is null) return;
        string query = ToolSearch.Text.Trim();
        displayedRoots = query.Length == 0 ? toolRoots :
            toolRoots.Select(root => root.Filter(query)).OfType<ToolTreeNode>().ToArray();
        projectingTools = true;
        try
        {
            ToolTree.ItemsSource = null;
            foreach (var node in displayedRoots.SelectMany(root => root.Walk()))
                node.IsSelected = node.Tool is not null && node.Tool.Id == activeTool?.Id;
            ToolTree.ItemsSource = displayedRoots;
        }
        finally { projectingTools = false; }
        UpdateToolTreeStatus();
        RefreshControls();
    }

    private void ToolTreeSelectionChanged(object sender, RoutedPropertyChangedEventArgs<object> e)
    {
        if (projectingTools || e.NewValue is not ToolTreeNode node) return;
        activeTool = node.Tool;
        BuildToolParameters();
        UpdateToolTreeStatus();
    }

    private void ToolTreeExpansionChanged(object sender, RoutedEventArgs e)
    {
        if (projectingTools) return;
        _ = Dispatcher.InvokeAsync(() =>
        {
            UpdateToolTreeStatus();
            RefreshControls();
        });
    }

    private void UpdateToolTreeStatus()
    {
        if (ToolTreeStatus is null) return;
        string text = displayedRoots.Count == 0 ? "没有匹配的工具。" : "";
        if (activeTool is { } tool && !ToolSelectionVisible)
            text = $"{text}当前工具「{tool.Label}」未显示。".Trim();
        ToolTreeStatus.Text = text;
        ToolTreeStatus.Visibility = text.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
    }
}

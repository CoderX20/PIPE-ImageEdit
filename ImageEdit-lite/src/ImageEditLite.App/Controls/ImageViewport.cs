using System.Windows;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using ImageEditLite.Core.Geometry;

namespace ImageEditLite.App.Controls;

public enum SelectionMode { Browse, Rectangle, Polygon }
public readonly record struct TileKey(int Level, int Col, int Row);

public sealed class ImageViewport : FrameworkElement
{
    private sealed record Tile(TileKey Key, Rect Bounds, BitmapSource Bitmap, long Bytes);
    private const long CacheBytes = 128L * 1024 * 1024;
    private static readonly Brush Checker = CreateChecker();
    private static readonly Pen SelectionPen = new(Brushes.DeepSkyBlue, 1.5);
    private static readonly Brush SelectionFill = new SolidColorBrush(Color.FromArgb(40, 0, 160, 255));
    private readonly Dictionary<TileKey, LinkedListNode<Tile>> tiles = new();
    private readonly LinkedList<Tile> recent = new();
    private long cacheBytes;
    private int width, height, displayedLevel;
    private BitmapSource? preview;
    private double scale = 1;
    private Vector offset;
    private bool fit = true, panning, drawing, polygonClosed;
    private Point lastMouse, selectionStart;
    private Rect rectangle = Rect.Empty;
    private readonly List<PixelPoint> polygon = [];
    private string? selectionError;
    private SelectionMode mode;

    public event Action? ViewChanged;
    public event Action? SelectionChanged;
    internal bool HasPreview => preview is not null;
    public double ZoomPercent => scale * VisualTreeHelper.GetDpi(this).DpiScaleX * 100;
    public bool SelectionReady => !drawing && (polygonClosed || polygon.Count == 0) && selectionError is null;
    public string? SelectionError => selectionError;
    public string RegionType => polygonClosed ? "polygon" : rectangle.IsEmpty ? "full" : "rectangle";

    public SelectionMode Mode
    {
        get => mode;
        set
        {
            mode = value;
            if (drawing || (polygon.Count != 0 && !polygonClosed)) ClearSelection();
            Cursor = mode == SelectionMode.Browse ? Cursors.Hand : Cursors.Cross;
        }
    }

    public ImageViewport()
    {
        Focusable = true;
        ClipToBounds = true;
        Cursor = Cursors.Hand;
    }

    public void ShowImage(int imageWidth, int imageHeight, bool reset)
    {
        if (width != imageWidth || height != imageHeight) reset = true;
        width = imageWidth;
        height = imageHeight;
        preview = null;
        tiles.Clear();
        recent.Clear();
        cacheBytes = 0;
        if (reset)
        {
            ClearSelection();
            Fit();
        }
        else UpdateView();
    }

    public void ShowPreview(BitmapSource bitmap)
    {
        preview = bitmap;
        InvalidateVisual();
    }

    public void ClearSelection()
    {
        drawing = polygonClosed = false;
        rectangle = Rect.Empty;
        polygon.Clear();
        selectionError = null;
        NotifySelection();
    }

    public object Region() => RegionType switch
    {
        "polygon" => new { type = "polygon", points = polygon.Select(p => new[] { p.X, p.Y }).ToArray() },
        "rectangle" => new
        {
            type = "rectangle", x = (int)rectangle.X, y = (int)rectangle.Y,
            width = (int)rectangle.Width, height = (int)rectangle.Height
        },
        _ => new { type = "full" }
    };

    public (int Width, int Height) RegionDimensions() => RegionType switch
    {
        "rectangle" => ((int)rectangle.Width, (int)rectangle.Height),
        "polygon" => (polygon.Max(p => p.X) - polygon.Min(p => p.X) + 1,
            polygon.Max(p => p.Y) - polygon.Min(p => p.Y) + 1),
        _ => (width, height)
    };

    public void Fit()
    {
        fit = true;
        if (width > 0 && height > 0 && ActualWidth > 0 && ActualHeight > 0)
        {
            scale = Math.Min(ActualWidth / width, ActualHeight / height);
            offset = new((ActualWidth - scale * width) / 2, (ActualHeight - scale * height) / 2);
        }
        UpdateView();
    }

    public void ActualSize() => ZoomTo(1 / VisualTreeHelper.GetDpi(this).DpiScaleX, Center);
    public void Zoom(double factor) => ZoomTo(scale * factor, Center);
    private Point Center => new(ActualWidth / 2, ActualHeight / 2);

    private void ZoomTo(double value, Point anchor)
    {
        if (width == 0) return;
        var image = ToImage(anchor);
        fit = false;
        scale = Math.Clamp(value, Math.Min(0.005, Math.Min(ActualWidth / width, ActualHeight / height)), 32);
        offset = new(anchor.X - image.X * scale, anchor.Y - image.Y * scale);
        UpdateView();
    }

    private void UpdateView()
    {
        InvalidateVisual();
        ViewChanged?.Invoke();
    }

    private void NotifySelection()
    {
        InvalidateVisual();
        SelectionChanged?.Invoke();
    }

    protected override void OnRenderSizeChanged(SizeChangedInfo sizeInfo)
    {
        base.OnRenderSizeChanged(sizeInfo);
        if (fit) Fit();
        else UpdateView();
    }

    protected override void OnDpiChanged(DpiScale oldDpi, DpiScale newDpi)
    {
        base.OnDpiChanged(oldDpi, newDpi);
        UpdateView();
    }

    public IReadOnlyList<TileKey> VisibleTiles(int tileSize)
    {
        if (width == 0 || height == 0 || tileSize < 1) return [];
        var bounds = Rect.Intersect(new Rect(0, 0, width, height),
            new Rect(ToImage(new Point()), new Size(ActualWidth / scale, ActualHeight / scale)));
        if (bounds.IsEmpty || bounds.Width == 0 || bounds.Height == 0) return [];
        int maxLevel = (int)Math.Ceiling(Math.Log2(Math.Max(width, height)));
        int level = Math.Clamp((int)Math.Round(Math.Log2(100 / ZoomPercent)), 0, maxLevel);
        if (displayedLevel != level)
        {
            displayedLevel = level;
            InvalidateVisual();
        }
        double size = tileSize * Math.Pow(2, level);
        int left = (int)Math.Floor(bounds.Left / size), top = (int)Math.Floor(bounds.Top / size);
        int right = (int)Math.Ceiling(bounds.Right / size) - 1, bottom = (int)Math.Ceiling(bounds.Bottom / size) - 1;
        var visible = new List<TileKey>();
        for (int y = top; y <= bottom; y++)
            for (int x = left; x <= right; x++)
                visible.Add(new(level, x, y));
        return visible.OrderBy(key => Math.Abs(key.Col - (left + right) / 2.0) +
                                      Math.Abs(key.Row - (top + bottom) / 2.0)).Take(128).ToArray();
    }

    public bool HasTile(TileKey key)
    {
        if (!tiles.TryGetValue(key, out var node)) return false;
        recent.Remove(node);
        recent.AddFirst(node);
        return true;
    }

    public void SetTile(TileKey key, BitmapSource bitmap, int x, int y)
    {
        if (HasTile(key)) return;
        double factor = Math.Pow(2, key.Level);
        var bounds = new Rect(x * factor, y * factor, Math.Min(bitmap.PixelWidth * factor, width - x * factor),
            Math.Min(bitmap.PixelHeight * factor, height - y * factor));
        long bytes = (long)bitmap.PixelWidth * bitmap.PixelHeight * Math.Max(32, bitmap.Format.BitsPerPixel) / 8;
        var node = recent.AddFirst(new Tile(key, bounds, bitmap, bytes));
        tiles.Add(key, node);
        cacheBytes += bytes;
        while (cacheBytes > CacheBytes && recent.Last is { } oldest)
        {
            cacheBytes -= oldest.Value.Bytes;
            tiles.Remove(oldest.Value.Key);
            recent.RemoveLast();
        }
        InvalidateVisual();
    }

    protected override void OnRender(DrawingContext dc)
    {
        dc.DrawRectangle(new SolidColorBrush(Color.FromRgb(35, 42, 54)), null, new Rect(RenderSize));
        if (width == 0) return;
        var bounds = ToView(new Rect(0, 0, width, height));
        dc.DrawRectangle(Checker, null, bounds);
        if (preview is not null) dc.DrawImage(preview, bounds);
        foreach (var tile in recent)
        {
            if (tile.Key.Level != displayedLevel) continue;
            var box = ToView(tile.Bounds);
            if (!box.IntersectsWith(new Rect(RenderSize))) continue;
            dc.DrawRectangle(Checker, null, box);
            dc.DrawImage(tile.Bitmap, box);
        }
        if (!rectangle.IsEmpty)
        {
            var outline = ToView(rectangle);
            dc.DrawRectangle(SelectionFill, SelectionPen, outline);
            foreach (var point in Corners(outline))
                dc.DrawEllipse(Brushes.White, SelectionPen, point, 3, 3);
        }
        if (polygon.Count == 0) return;
        var geometry = new StreamGeometry();
        using (var line = geometry.Open())
        {
            line.BeginFigure(ToView(polygon[0]), polygonClosed, polygonClosed);
            for (int i = 1; i < polygon.Count; i++) line.LineTo(ToView(polygon[i]), true, false);
        }
        dc.DrawGeometry(polygonClosed ? SelectionFill : null, SelectionPen, geometry);
        foreach (var point in polygon)
            dc.DrawEllipse(Brushes.White, SelectionPen, ToView(point), 3, 3);
    }

    private Point ToImage(Point p) => new((p.X - offset.X) / scale, (p.Y - offset.Y) / scale);
    private Point ToView(PixelPoint p) => new(p.X * scale + offset.X, p.Y * scale + offset.Y);
    private Rect ToView(Rect r) => new(r.X * scale + offset.X, r.Y * scale + offset.Y, r.Width * scale, r.Height * scale);
    private Point ClipPoint(Point p) => new(Math.Clamp(p.X, 0, width), Math.Clamp(p.Y, 0, height));
    private static Point[] Corners(Rect box) => [box.TopLeft, box.TopRight, box.BottomRight, box.BottomLeft];

    protected override void OnMouseWheel(MouseWheelEventArgs e)
    {
        ZoomTo(scale * Math.Pow(1.2, e.Delta / 120.0), e.GetPosition(this));
        e.Handled = true;
    }

    protected override void OnMouseLeftButtonDown(MouseButtonEventArgs e)
    {
        if (width == 0) return;
        Focus();
        lastMouse = e.GetPosition(this);
        if (mode == SelectionMode.Browse || Keyboard.IsKeyDown(Key.Space))
        {
            panning = true;
            CaptureMouse();
        }
        else
        {
            var raw = ToImage(lastMouse);
            bool inside = raw.X >= 0 && raw.X < width && raw.Y >= 0 && raw.Y < height;
            if (mode == SelectionMode.Rectangle)
            {
                int corner = rectangle.IsEmpty ? -1 : Array.FindIndex(Corners(ToView(rectangle)),
                    point => (point - lastMouse).Length <= 8);
                if (corner < 0)
                {
                    if (!inside) return;
                    ClearSelection();
                    selectionStart = raw;
                }
                else selectionStart = Corners(rectangle)[(corner + 2) % 4];
                drawing = true;
                CaptureMouse();
                NotifySelection();
            }
            else
            {
                if (!inside) return;
                if (polygonClosed || !rectangle.IsEmpty) ClearSelection();
                if (e.ClickCount > 1) ClosePolygon();
                else
                {
                    var point = new PixelPoint((int)raw.X, (int)raw.Y);
                    if (polygon.Count == 0 || polygon[^1] != point) polygon.Add(point);
                    selectionError = null;
                    NotifySelection();
                }
            }
        }
        e.Handled = true;
    }

    protected override void OnMouseMove(MouseEventArgs e)
    {
        var p = e.GetPosition(this);
        if (panning)
        {
            fit = false;
            offset += p - lastMouse;
            UpdateView();
        }
        if (drawing)
        {
            var end = ClipPoint(ToImage(p));
            rectangle = new Rect(new Point(Math.Floor(Math.Min(selectionStart.X, end.X)),
                Math.Floor(Math.Min(selectionStart.Y, end.Y))), new Point(Math.Ceiling(Math.Max(selectionStart.X, end.X)),
                Math.Ceiling(Math.Max(selectionStart.Y, end.Y))));
            NotifySelection();
        }
        lastMouse = p;
    }

    protected override void OnMouseLeftButtonUp(MouseButtonEventArgs e)
    {
        if (!drawing && !panning) return;
        panning = drawing = false;
        if (!rectangle.IsEmpty && (rectangle.Width == 0 || rectangle.Height == 0)) rectangle = Rect.Empty;
        ReleaseMouseCapture();
        NotifySelection();
        e.Handled = true;
    }

    protected override void OnLostMouseCapture(MouseEventArgs e)
    {
        base.OnLostMouseCapture(e);
        if (drawing) ClearSelection();
        panning = false;
    }

    protected override void OnKeyDown(KeyEventArgs e)
    {
        if (width == 0) return;
        switch (e.Key)
        {
            case Key.Enter when polygon.Count > 0 && !polygonClosed: ClosePolygon(); break;
            case Key.Escape: ClearSelection(); break;
            case Key.Add or Key.OemPlus: Zoom(1.2); break;
            case Key.Subtract or Key.OemMinus: Zoom(1 / 1.2); break;
            case Key.Left: Pan(40, 0); break;
            case Key.Right: Pan(-40, 0); break;
            case Key.Up: Pan(0, 40); break;
            case Key.Down: Pan(0, -40); break;
            default: return;
        }
        e.Handled = true;
    }

    private void Pan(double x, double y)
    {
        fit = false;
        offset += new Vector(x, y);
        UpdateView();
    }

    private void ClosePolygon()
    {
        polygonClosed = EditRegion.IsSimplePolygon(polygon);
        selectionError = polygonClosed ? null : "多边形需要至少三个不同顶点，且不能自交或重叠。";
        NotifySelection();
    }

    private static Brush CreateChecker()
    {
        var pattern = new DrawingGroup();
        using (var drawing = pattern.Open())
        {
            drawing.DrawRectangle(Brushes.LightGray, null, new Rect(0, 0, 16, 16));
            drawing.DrawRectangle(Brushes.WhiteSmoke, null, new Rect(0, 0, 8, 8));
            drawing.DrawRectangle(Brushes.WhiteSmoke, null, new Rect(8, 8, 8, 8));
        }
        var brush = new DrawingBrush(pattern)
        {
            TileMode = TileMode.Tile, ViewportUnits = BrushMappingMode.Absolute, Viewport = new Rect(0, 0, 16, 16)
        };
        brush.Freeze();
        return brush;
    }
}

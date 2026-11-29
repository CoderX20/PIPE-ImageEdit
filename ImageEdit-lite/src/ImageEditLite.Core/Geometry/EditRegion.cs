namespace ImageEditLite.Core.Geometry;

public readonly record struct PixelPoint(int X, int Y);

public static class EditRegion
{
    public static bool IsSimplePolygon(IReadOnlyList<PixelPoint> points)
    {
        if (points.Count < 3 || points.Distinct().Count() != points.Count) return false;
        decimal area = 0;
        for (int i = 0; i < points.Count; i++)
        {
            var previous = points[(i + points.Count - 1) % points.Count];
            var a = points[i];
            var b = points[(i + 1) % points.Count];
            area += (decimal)a.X * b.Y - (decimal)a.Y * b.X;
            if (Cross(previous, a, b) == 0 && (Contains(previous, a, b) || Contains(a, b, previous)))
                return false;
            for (int j = i + 2; j < points.Count; j++)
            {
                if ((i == 0 && j == points.Count - 1) ||
                    !Intersects(a, b, points[j], points[(j + 1) % points.Count])) continue;
                return false;
            }
        }
        return area != 0;
    }

    private static long Cross(PixelPoint a, PixelPoint b, PixelPoint c) =>
        ((long)b.X - a.X) * ((long)c.Y - a.Y) - ((long)b.Y - a.Y) * ((long)c.X - a.X);

    private static bool Contains(PixelPoint a, PixelPoint b, PixelPoint p) =>
        p.X >= Math.Min(a.X, b.X) && p.X <= Math.Max(a.X, b.X) &&
        p.Y >= Math.Min(a.Y, b.Y) && p.Y <= Math.Max(a.Y, b.Y);

    private static bool Intersects(PixelPoint a, PixelPoint b, PixelPoint c, PixelPoint d)
    {
        var abc = Cross(a, b, c);
        var abd = Cross(a, b, d);
        var cda = Cross(c, d, a);
        var cdb = Cross(c, d, b);
        return (abc == 0 && Contains(a, b, c)) || (abd == 0 && Contains(a, b, d)) ||
               (cda == 0 && Contains(c, d, a)) || (cdb == 0 && Contains(c, d, b)) ||
               (Math.Sign(abc) != Math.Sign(abd) && Math.Sign(cda) != Math.Sign(cdb)
                && abc != 0 && abd != 0 && cda != 0 && cdb != 0);
    }
}

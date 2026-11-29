using ImageEditLite.Core.Geometry;

namespace ImageEditLite.Core.Tests;

public sealed class RegionTests
{
    [Fact]
    public void PolygonAcceptsConcaveShape() =>
        Assert.True(EditRegion.IsSimplePolygon([new(0, 0), new(5, 0), new(2, 2), new(5, 5), new(0, 5)]));

    [Fact]
    public void PolygonRejectsCrossingAndOverlappingEdges()
    {
        Assert.False(EditRegion.IsSimplePolygon([new(0, 0), new(5, 4), new(0, 5), new(2, 0)]));
        Assert.False(EditRegion.IsSimplePolygon([new(0, 0), new(5, 0), new(2, 0), new(5, 5), new(0, 5)]));
        Assert.False(EditRegion.IsSimplePolygon([new(0, 0), new(5, 0), new(5, 5), new(5, 0)]));
    }
}

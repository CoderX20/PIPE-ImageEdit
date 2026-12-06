using System.Text.Json;
using ImageEditLite.Core.Contracts;

namespace ImageEditLite.Core.Models;

public sealed record ImageSession(string Id, int Version, int SavedVersion, string Path, bool Dirty,
    bool CanUndo, bool CanRedo, int Width, int Height, int BitDepth, int Pages, bool Alpha, JsonElement Metadata)
{
    public string? ColorReferenceId { get; init; }
    public JsonElement ColorReferenceRegion { get; init; }

    public static ImageSession From(JsonElement value)
    {
        var meta = value.Field("image");
        var session = new ImageSession(value.Text("sessionId") ?? "", value.Integer("version"),
            value.Integer("savedVersion"), value.Text("path") ?? "", value.Flag("dirty"),
            false, false, meta.Integer("width"), meta.Integer("height"),
            meta.Integer("bitDepth"), meta.Integer("pageCount", 1), meta.Flag("alpha"), meta);
        if (session.Id.Length == 0 || session.Version < 1 || session.Width < 1 || session.Height < 1)
            throw new InvalidDataException("PIPE 返回的图像会话信息不完整。");
        return session with
        {
            ColorReferenceId = value.Text("colorReferenceId"),
            ColorReferenceRegion = value.Field("colorReferenceRegion")
        };
    }
}

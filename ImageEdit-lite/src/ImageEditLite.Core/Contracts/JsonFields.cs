using System.Text.Json;

namespace ImageEditLite.Core.Contracts;

public static class JsonFields
{
    public static JsonElement Field(this JsonElement value, string name) =>
        value.ValueKind == JsonValueKind.Object && value.TryGetProperty(name, out var property) ? property : default;

    public static string? Text(this JsonElement value, string name) =>
        value.Field(name) is { ValueKind: JsonValueKind.String } property ? property.GetString() : null;

    public static int Integer(this JsonElement value, string name, int fallback = 0) =>
        value.Field(name) is { ValueKind: JsonValueKind.Number } property && property.TryGetInt32(out int result)
            ? result : fallback;

    public static bool Flag(this JsonElement value, string name) => value.Field(name).ValueKind == JsonValueKind.True;

    public static IEnumerable<JsonElement> Items(this JsonElement value) =>
        value.ValueKind == JsonValueKind.Array ? value.EnumerateArray() : Enumerable.Empty<JsonElement>();
}

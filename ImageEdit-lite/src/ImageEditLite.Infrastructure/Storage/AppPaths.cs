using System.Text.Json;

namespace ImageEditLite.Infrastructure.Storage;

public sealed class AppPaths
{
    public string Root { get; }
    public string Engine { get; }
    public string Data => Path.Combine(Root, "data");
    public string Workspace => Path.Combine(Data, "sessions");
    public string Config => Path.Combine(Root, "config", "pipe.json");
    public string Settings => Path.Combine(Root, "config", "app.json");
    public string Logs => Path.Combine(Data, "logs");
    public string Models => Path.Combine(Root, "models");

    public AppPaths(string? root = null, string? engine = null)
    {
        var basePath = Path.GetFullPath(root ?? AppContext.BaseDirectory);
        var repository = root is null && !File.Exists(Path.Combine(basePath, "engine", "PIPE.exe"))
            ? FindDevelopmentRoot(basePath) : null;
        Root = repository is null ? basePath : Path.Combine(repository, "artifacts", "dev");
        Engine = Path.GetFullPath(engine ?? (repository is null
            ? Path.Combine(Root, "engine", "PIPE.exe")
            : Path.Combine(repository, "..", "PIPE", "dist", "0.3.3", "PIPE", "PIPE.exe")));
    }

    private static string? FindDevelopmentRoot(string folder)
    {
        for (var current = new DirectoryInfo(folder); current is not null; current = current.Parent)
        {
            if (File.Exists(Path.Combine(current.FullName, "ImageEditLite.sln")))
                return current.FullName;
        }
        return null;
    }

    public int Prepare()
    {
        foreach (var path in new[] { Workspace, Logs, Models, Path.GetDirectoryName(Config)!, Path.Combine(Data, "temp"),
            Path.Combine(Data, "cache", "runtime", "huggingface", "hub"), Path.Combine(Data, "cache", "runtime", "torch"),
            Path.Combine(Data, "cache", "runtime", "xdg"), Path.Combine(Data, "cache", "runtime", "cuda"),
            Path.Combine(Data, "cache", "runtime", "python") })
            PrepareDirectory(path);

        CheckFile(Config);
        CheckFile(Settings);
        if (!File.Exists(Config))
        {
            SaveJson(Config, new
            {
                engine = new { offline = true },
                image = new { tileSize = 512, memoryCacheMB = 256, preserveMetadata = true },
                history = new { maxSteps = 15 },
                workspace = new { maxCacheSizeMB = 20480, recoverUnsaved = true },
                lifecycle = new { shutdownGraceMs = 10000, heartbeatTimeoutMs = 15000 }
            });
        }
        using var json = JsonDocument.Parse(File.ReadAllText(Config));
        return json.RootElement.TryGetProperty("image", out var image) &&
            image.TryGetProperty("tileSize", out var tile) ? tile.GetInt32() : 512;
    }

    private static void PrepareDirectory(string path)
    {
        var parent = Path.GetDirectoryName(path);
        if (parent is not null) PrepareDirectory(parent);
        if (!Directory.Exists(path)) Directory.CreateDirectory(path);
        CheckFile(path);
    }

    private static void CheckFile(string path)
    {
        try
        {
            if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                throw new IOException($"程序目录内的路径指向其他位置：{path}");
        }
        catch (FileNotFoundException) { }
    }

    public static void SaveJson<T>(string path, T value)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        var temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            File.WriteAllText(temporary, JsonSerializer.Serialize(value, new JsonSerializerOptions { WriteIndented = true }));
            CheckFile(path);
            if (File.Exists(path))
            {
                var backup = path + ".bak";
                CheckFile(backup);
                File.Replace(temporary, path, backup);
            }
            else
            {
                File.Move(temporary, path);
            }
        }
        finally
        {
            if (File.Exists(temporary))
                File.Delete(temporary);
        }
    }

    public string? ModelReference(string path)
    {
        var relativePath = Path.GetRelativePath(Models, Path.GetFullPath(path));
        return IsWithin(relativePath) ? relativePath : null;
    }

    public string PrepareModelManifests()
    {
        var directory = Path.Combine(Models, ".registered");
        PrepareDirectory(directory);
        return directory;
    }

    public string? ResolveModelReference(string relativePath)
    {
        if (!IsWithin(relativePath)) return null;
        var path = Path.GetFullPath(relativePath, Models);
        return ModelReference(path) is not null && File.Exists(path) ? path : null;
    }

    private static bool IsWithin(string relativePath) =>
        !Path.IsPathRooted(relativePath) && relativePath != ".." &&
        !relativePath.StartsWith(".." + Path.DirectorySeparatorChar);

    public bool OwnsDisplayFile(string path)
    {
        var local = Path.GetRelativePath(Workspace, Path.GetFullPath(path));
        if (!IsWithin(local) || !string.Equals(Path.GetExtension(local), ".png", StringComparison.OrdinalIgnoreCase))
            return false;
        for (var file = Path.GetFullPath(path); ; file = Path.GetDirectoryName(file)!)
        {
            if ((File.GetAttributes(file) & FileAttributes.ReparsePoint) != 0) return false;
            if (string.Equals(file, Workspace, StringComparison.OrdinalIgnoreCase)) return true;
        }
    }
}

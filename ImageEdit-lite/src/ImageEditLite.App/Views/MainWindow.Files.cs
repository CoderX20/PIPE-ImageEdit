using System.ComponentModel;
using System.IO;
using System.Text.Json;
using System.Windows;
using ImageEditLite.Core.Contracts;
using ImageEditLite.Core.Models;
using ImageEditLite.Infrastructure.Pipe;
using Microsoft.Win32;

namespace ImageEditLite.App.Views;

public partial class MainWindow
{
    private async void OpenClick(object sender, RoutedEventArgs e)
    {
        if (busy || pipe?.IsConnected != true) return;
        var dialog = new OpenFileDialog { Title = "打开图像", Filter = ImageFilter, CheckFileExists = true };
        if (dialog.ShowDialog(this) == true) await OpenAsync(dialog.FileName);
    }

    private async void OnDrop(object sender, DragEventArgs e)
    {
        if (busy || pipe?.IsConnected != true || e.Data.GetData(DataFormats.FileDrop) is not string[] { Length: > 0 } paths)
            return;
        await OpenAsync(paths[0]);
    }

    private async Task OpenAsync(string path)
    {
        try { path = Path.GetFullPath(path); }
        catch (Exception error) { Report("打开图像", error); return; }
        if (!await ConfirmUnsavedAsync()) return;
        int page = 0;
        if (Path.GetExtension(path).ToLowerInvariant() is ".tif" or ".tiff" or ".bigtiff")
        {
            JsonElement metadata = default;
            if (!await RunUiAsync("读取 TIFF 图像信息", async () =>
            {
                metadata = await RunPipeAsync("image.info", new { input = path });
            })) return;
            int pages = metadata.Integer("pageCount", 1);
            if (pages > 1)
            {
                var choice = new FormDialog(this, "打开 TIFF 页面", "打开");
                var selected = choice.AddInput($"页码（1–{pages}）", "1");
                if (choice.ShowDialog() != true) return;
                if (!int.TryParse(selected.Text, out int number) || number < 1 || number > pages)
                {
                    MessageBox.Show(this, $"请输入 1 到 {pages} 之间的页码。", "打开 TIFF 页面");
                    return;
                }
                page = number - 1;
            }
        }
        await RunUiAsync("打开图像", async () =>
        {
            var previous = image;
            var state = await RunPipeAsync("image.open", new { input = path, page });
            await SetImageAsync(state, reset: true);
            if (previous is not null)
            {
                try { await RunPipeAsync("image.close", session: previous); }
                catch (Exception error) { Log("释放旧会话 · " + error.Message); }
            }
        });
    }

    private async void SaveClick(object sender, RoutedEventArgs e) => await SaveAsync(false);
    private async void SaveAsClick(object sender, RoutedEventArgs e) => await SaveAsync(true);

    private async Task<bool> SaveAsync(bool asNew)
    {
        if (busy || image is not { } original || pipe?.IsConnected != true) return false;
        asNew |= original.Pages > 1;
        var parameters = new Dictionary<string, object> { ["overwrite"] = true };
        var extension = Path.GetExtension(original.Path).ToLowerInvariant();
        if (!asNew && original.Alpha && extension is ".jpg" or ".jpeg" or ".bmp")
        {
            MessageBox.Show(this, "当前图像含透明通道。请另存为 PNG 或 TIFF 以保留透明度。", "保存图像");
            asNew = true;
        }
        if (asNew)
        {
            var save = new SaveFileDialog
            {
                Title = "另存为", DefaultExt = ".png", AddExtension = true, OverwritePrompt = true,
                Filter = "PNG|*.png|TIFF|*.tif|BigTIFF|*.bigtiff|JPEG|*.jpg|WebP|*.webp|BMP|*.bmp",
                FileName = Path.GetFileNameWithoutExtension(original.Path)
            };
            if (save.ShowDialog(this) != true) return false;
            parameters["overwrite"] = File.Exists(save.FileName);
            extension = Path.GetExtension(save.FileName).ToLowerInvariant();
            if (original.Alpha && extension is ".jpg" or ".jpeg" or ".bmp")
            {
                MessageBox.Show(this, "PIPE 支持将透明通道保存到 PNG 或 TIFF。请选择支持透明度的格式。", "另存为");
                return false;
            }
            var options = new FormDialog(this, "保存选项", "保存");
            options.AddParagraph(save.FileName);
            if (original.Pages > 1) options.AddParagraph("本次只保存当前页面。");
            var preserve = new System.Windows.Controls.CheckBox { Content = "尽量保留原始元数据", IsChecked = true,
                Margin = new Thickness(0, 0, 0, 12) };
            options.Body.Children.Add(preserve);
            System.Windows.Controls.TextBox? numeric = null;
            System.Windows.Controls.ComboBox? compression = null;
            if (extension == ".png") numeric = options.AddInput("PNG 压缩级别（0–9）", "6");
            else if (extension is ".tif" or ".tiff" or ".bigtiff")
                compression = options.AddChoice("TIFF 压缩", ["deflate", "lzw", "none", "packbits", "zstd", "jpeg"]);
            else if (extension is ".jpg" or ".jpeg" or ".webp")
                numeric = options.AddInput("编码质量（1–100）", "90");
            if (options.ShowDialog() != true) return false;
            if (numeric is not null)
            {
                bool png = extension == ".png";
                if (!int.TryParse(numeric.Text, out int value) || value < (png ? 0 : 1) || value > (png ? 9 : 100))
                {
                    MessageBox.Show(this, "保存参数超出范围。", "另存为");
                    return false;
                }
                parameters[png ? "compression" : "quality"] = value;
            }
            if (compression?.SelectedItem is string method) parameters["compression"] = method;
            parameters["preserveMetadata"] = preserve.IsChecked == true;
            parameters["output"] = save.FileName;
        }
        else if (extension is ".jpg" or ".jpeg" &&
                 MessageBox.Show(this, "保存会重新编码并覆盖当前 JPEG。继续保存？", "保存图像",
                     MessageBoxButton.OKCancel, MessageBoxImage.Warning) != MessageBoxResult.OK)
        {
            return false;
        }

        return await RunUiAsync(asNew ? "另存图像" : "保存图像", async () =>
        {
            var saved = await RunPipeAsync(asNew ? "image.save_as" : "image.save", parameters, original);
            await SetImageAsync(saved);
            var warnings = saved.Field("warnings").Items().Select(value => value.ToString()).ToArray();
            if (warnings.Length > 0)
                MessageBox.Show(this, string.Join(Environment.NewLine, warnings), "保存提示", MessageBoxButton.OK,
                    MessageBoxImage.Information);
        });
    }

    private async Task<bool> ConfirmUnsavedAsync()
    {
        if (image?.Dirty != true) return true;
        var answer = MessageBox.Show(this, "当前图像有未保存的修改。是否先保存？", "未保存的修改",
            MessageBoxButton.YesNoCancel, MessageBoxImage.Warning);
        if (answer == MessageBoxResult.Yes) return await SaveAsync(false);
        return answer == MessageBoxResult.No;
    }

    private async void CloseImageClick(object sender, RoutedEventArgs e)
    {
        if (!await ConfirmUnsavedAsync() || image is not { } session) return;
        await RunUiAsync("关闭图像", async () =>
        {
            await RunPipeAsync("image.close", session: session);
            DropImage();
        });
    }

    private List<int> historyVersions = [];
    private int historyIndex;
    private int historyLimit = 15;

    private async Task CommitEditAsync(ImageSession source, JsonElement result, bool reset = false)
    {
        var candidate = ImageSession.From(result);
        if (image?.Id != source.Id || image.Version != source.Version || candidate.Id != source.Id)
            throw new InvalidDataException("编辑结果对应的原图已切换。");
        if (candidate.Version == source.Version) return;

        var nextHistory = historyVersions.Take(historyIndex + 1).Append(candidate.Version)
            .TakeLast(historyLimit + 1).ToList();
        var state = await RunPipeAsync("image.retain", new { retainVersions = nextHistory }, candidate);
        historyVersions = nextHistory;
        historyIndex = nextHistory.Count - 1;
        await SetImageAsync(state, reset);
    }

    private async void UndoClick(object sender, RoutedEventArgs e) => await MoveHistoryAsync(-1, "撤销");
    private async void RedoClick(object sender, RoutedEventArgs e) => await MoveHistoryAsync(1, "重做");

    private async Task MoveHistoryAsync(int direction, string label)
    {
        int target = historyIndex + direction;
        if (image is not { } session || target < 0 || target >= historyVersions.Count) return;
        await RunUiAsync(label, async () =>
        {
            var selected = session with { Version = historyVersions[target] };
            var state = await RunPipeAsync("image.retain", new { retainVersions = historyVersions }, selected);
            historyIndex = target;
            await SetImageAsync(state);
        });
    }

    private void InfoClick(object sender, RoutedEventArgs e)
    {
        if (image is not { } session) return;
        var dialog = new FormDialog(this, "图像属性", "关闭", 525);
        dialog.AddParagraph(session.Path);
        dialog.AddParagraph(FormatMetrics(session.Metadata));
        dialog.ShowDialog();
    }

    private async void OnClosing(object? sender, CancelEventArgs e)
    {
        if (exitApproved) return;
        e.Cancel = true;
        if (closing) return;
        if (busy)
        {
            if (taskId is not null && MessageBox.Show(this, "任务仍在运行。是否发送取消请求？", "退出",
                MessageBoxButton.YesNo, MessageBoxImage.Question) == MessageBoxResult.Yes) await CancelActiveAsync();
            else TaskLabel.Text = "请等待当前操作结束，再关闭窗口。";
            return;
        }
        if (pipe?.IsConnected == true && !await ConfirmUnsavedAsync()) return;
        closing = true;
        RefreshControls();
        tilesTimer.Stop();
        try
        {
            if (pipe is { } client)
            {
                if (image is { } session && client.IsConnected)
                    await client.RunAsync("image.close", session: session.Id).WaitAsync(TimeSpan.FromSeconds(5));
                await client.DisposeAsync();
            }
        }
        catch (Exception error)
        {
            Log(error.Message);
            if (pipe is { } client)
            {
                client.ForceStop();
                await client.DisposeAsync();
            }
        }
        finally
        {
            updateTimer.Stop();
            exitApproved = true;
            await Dispatcher.InvokeAsync(Close);
        }
    }

    private async void CancelClick(object sender, RoutedEventArgs e) => await CancelActiveAsync();

    private async Task CancelActiveAsync()
    {
        if (taskId is not { } id || pipe?.IsConnected != true) return;
        try
        {
            var result = await Pipe.ControlAsync("task.cancel", new { taskId = id });
            if (result.Flag("accepted")) phase = "已请求取消";
            else Log("当前任务已结束或已经提交。");
        }
        catch (Exception error) { Report("取消任务", error); }
    }

    private async void TerminateClick(object sender, RoutedEventArgs e)
    {
        if (pipe?.IsConnected != true) return;
        var id = taskId;
        if (id is not null)
        {
            if (MessageBox.Show(this, "是否强制结束当前任务的工作进程？", "强制终止",
                MessageBoxButton.YesNo, MessageBoxImage.Warning) != MessageBoxResult.Yes) return;
            try
            {
                var result = await Pipe.ControlAsync("task.terminate", new { taskId = id });
                if (result.Flag("accepted")) phase = "正在终止任务";
                else Log("当前任务已结束或已经提交。");
                return;
            }
            catch (Exception error) { Log("终止任务未确认 · " + error.Message); }
        }
        if (pipe?.IsConnected == true && MessageBox.Show(this, "是否停止本窗口的 PIPE 引擎和它的工作进程？",
            "停止引擎", MessageBoxButton.YesNo, MessageBoxImage.Warning) == MessageBoxResult.Yes)
            pipe.ForceStop();
    }

    private async void RestartClick(object sender, RoutedEventArgs e) => await RestartEngineAsync();

    private async Task RestartEngineAsync()
    {
        if (pipe?.IsConnected == true && !await ConfirmUnsavedAsync()) return;
        await RunUiAsync("重启引擎", async () =>
        {
            if (image is { } session && pipe?.IsConnected == true)
                await RunPipeAsync("image.close", session: session);
            DropImage();
            await ConnectAsync();
        });
    }

    private async void RecoverClick(object sender, RoutedEventArgs e)
    {
        JsonElement recovery = default;
        if (!await RunUiAsync("查询恢复项", async () => recovery = await RunPipeAsync("session.list"))) return;
        var items = recovery.Field("recoveries").Items().ToArray();
        if (items.Length == 0)
        {
            MessageBox.Show(this, "没有可恢复的图像。", "会话恢复");
            return;
        }
        var dialog = new FormDialog(this, "恢复未保存图像", "恢复", 560);
        var selected = dialog.AddChoice("恢复项", items.Select(item => item.Text("path") ?? ""));
        if (dialog.ShowDialog() != true || selected.SelectedIndex < 0 || !await ConfirmUnsavedAsync()) return;
        string? id = items[selected.SelectedIndex].Text("recoveryId");
        await RunUiAsync("恢复会话", async () =>
        {
            var previous = image;
            var state = await RunPipeAsync("session.recover", new { recoveryId = id });
            await SetImageAsync(state);
            if (previous is not null) await RunPipeAsync("image.close", session: previous);
        });
    }

    private async Task RunSmokeAsync(string path)
    {
        bool passed = false;
        try
        {
            if (!await RunUiAsync("启动引擎", ConnectAsync)) return;
            historyLimit = 15;
            await OpenAsync(path);
            if (image is not { } original || !Viewport.HasPreview || !ApplyButton.IsEnabled) return;
            await ApplyTraditionalAsync(original, "sharpen", Viewport.Region(), new { amount = 1.2 });
            if (image is not { Dirty: true, CanUndo: true }) return;
            await MoveHistoryAsync(-1, "撤销");
            if (image is not { Dirty: false, CanRedo: true } undone || undone.Version != original.Version) return;
            await MoveHistoryAsync(1, "重做");
            if (image is not { Dirty: true, CanUndo: true, CanRedo: false }) return;
            await MoveHistoryAsync(-1, "撤销");
            for (int index = 0; index <= historyLimit; index++)
            {
                if (image is not { } current || !await ApplyTraditionalAsync(current, "sharpen",
                    Viewport.Region(), new { amount = 1.2 })) return;
            }
            if (historyVersions.Count != historyLimit + 1 || historyVersions.Contains(original.Version) ||
                image is not { CanRedo: false } final) return;
            await RunUiAsync("关闭图像", async () =>
            {
                await RunPipeAsync("image.close", session: final);
                DropImage();
            });
            passed = image is null;
        }
        catch (Exception error) { Log("界面烟雾测试 · " + error.Message); }
        finally
        {
            closing = exitApproved = true;
            tilesTimer.Stop();
            updateTimer.Stop();
            try { if (pipe is { } client) await client.DisposeAsync(); }
            catch (Exception) { passed = false; }
            Application.Current.Shutdown(passed ? 0 : 1);
        }
    }
}

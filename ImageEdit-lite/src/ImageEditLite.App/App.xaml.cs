using System.Windows;
using ImageEditLite.App.Views;

namespace ImageEditLite.App;

public partial class App : Application
{
    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);
        bool smoke = e.Args is ["--smoke", _];
        string? file = smoke ? e.Args[1] : e.Args.Length == 1 ? e.Args[0] : null;
        var window = new MainWindow(file, smoke);
        MainWindow = window;
        if (smoke)
        {
            window.ShowInTaskbar = false;
            window.ShowActivated = false;
            window.Opacity = 0;
        }
        window.Show();
    }
}

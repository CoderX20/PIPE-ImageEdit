using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace ImageEditLite.App.Views;

internal sealed class FormDialog : Window
{
    public StackPanel Body { get; } = new();
    public Button Accept { get; }
    public FormDialog(Window owner, string title, string accept = "确定", int width = 460)
    {
        Owner = owner;
        Title = title;
        Width = width;
        MinWidth = 380;
        SizeToContent = SizeToContent.Height;
        MaxHeight = Math.Max(320, SystemParameters.WorkArea.Height - 64);
        WindowStartupLocation = WindowStartupLocation.CenterOwner;
        ShowInTaskbar = false;
        Background = Brushes.White;
        FontFamily = owner.FontFamily;
        FontSize = owner.FontSize;
        var layout = new DockPanel { Margin = new Thickness(18) };
        var buttons = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
        Accept = new Button { Content = accept, IsDefault = true, MinWidth = 82, Padding = new Thickness(10, 5, 10, 5) };
        Accept.Click += (_, _) => DialogResult = true;
        buttons.Children.Add(Accept);
        buttons.Children.Add(new Button
        {
            Content = "返回", IsCancel = true, MinWidth = 82, Margin = new Thickness(8, 0, 0, 0),
            Padding = new Thickness(10, 5, 10, 5)
        });
        DockPanel.SetDock(buttons, Dock.Bottom);
        layout.Children.Add(buttons);
        layout.Children.Add(new ScrollViewer { Content = Body, VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            Margin = new Thickness(0, 0, 0, 12) });
        Content = layout;
    }

    public void AddParagraph(string value) => Body.Children.Add(new TextBlock
    {
        Text = value, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 9)
    });

    public TextBox AddInput(string label, string value)
    {
        AddParagraph(label);
        var input = new TextBox { Text = value, Margin = new Thickness(0, 0, 0, 10), MinHeight = 27 };
        Body.Children.Add(input);
        return input;
    }

    public ComboBox AddChoice(string label, IEnumerable<string> items, int selected = 0)
    {
        AddParagraph(label);
        var choice = new ComboBox
        {
            ItemsSource = items.ToArray(), SelectedIndex = selected, MinHeight = 27, Margin = new Thickness(0, 0, 0, 10)
        };
        Body.Children.Add(choice);
        return choice;
    }
}

// The window's pieces, as Main.qml draws them: frosted glass, pill buttons with a ring of colour for what's chosen, switches, badges, rounded
// pictures, rows with a dot, and the palette (gui.theme's modern light and dark).
using System;
using System.Collections.Generic;
using System.IO;
using System.Threading;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Effects;
using System.Windows.Media.Imaging;
using System.Windows.Shapes;
using System.Windows.Threading;

namespace BuilderWindow
{
    public static class Pal
    {
        static readonly Dictionary<string, string> light = new Dictionary<string, string> {
            {"bg","#eef2f5"},{"panel","#d9ffffff"},{"panel2","#8cffffff"},{"line","#dde4ea"},{"text","#17212b"},{"muted","#56636f"},{"accent","#0a7fa8"},
            {"onAccent","#ffffff"},{"accentText","#0a6f93"},{"red","#c8283c"},{"track","#b9c4cd"},{"navActive","#e1f1f7"},{"dangerBg","#fde3e6"},
            {"dangerFg","#9b1c2c"},{"okBg","#d9f2e6"},{"okFg","#13603b"},{"warnBg","#fdecc8"},{"warnFg","#7a4b00"},{"idleBg","#e5e9ed"},{"idleFg","#46525d"},
            {"okDot","#2e9e6a"},{"logBg","#121a21"},{"logText","#b9e6f5"},{"dim","#73000000"},{"shadow","#26000000"},{"hover","#eef3f6"},
            {"bgTop","#e8f1f8"},{"bgBottom","#f5f0fa"},{"glass","#b8ffffff"},{"glassStrong","#e6ffffff"},{"glassLine","#f0ffffff"},
            {"ring1","#29b6e8"},{"ring2","#8f6cf0"},{"ring3","#ef6fae"},{"bubble1","#8fdcf7"},{"bubble2","#f7b2d2"},{"bubble3","#ffe3a1"}};
        static readonly Dictionary<string, string> dark = new Dictionary<string, string> {
            {"bg","#0f151b"},{"panel","#cc17212a"},{"panel2","#99243240"},{"line","#2a3843"},{"text","#e8eef3"},{"muted","#9fb0bd"},{"accent","#36c2ec"},
            {"onAccent","#06212c"},{"accentText","#62d2f3"},{"red","#ff7a88"},{"track","#3a4955"},{"navActive","#1f3a48"},{"dangerBg","#4a1c24"},
            {"dangerFg","#ffb3bd"},{"okBg","#173b2b"},{"okFg","#7fe0ae"},{"warnBg","#3d2f12"},{"warnFg","#f4c46a"},{"idleBg","#26313a"},{"idleFg","#b3c0cb"},
            {"okDot","#3fbf85"},{"logBg","#0a0f14"},{"logText","#b9e6f5"},{"dim","#a6000000"},{"shadow","#66000000"},{"hover","#22303b"},
            {"bgTop","#141b26"},{"bgBottom","#1c1626"},{"glass","#9e1d2833"},{"glassStrong","#d91d2833"},{"glassLine","#33ffffff"},
            {"ring1","#36c2ec"},{"ring2","#a58bff"},{"ring3","#ff86c0"},{"bubble1","#1d6a8a"},{"bubble2","#7a3560"},{"bubble3","#7a6430"}};
        public static bool Dark;
        static readonly Dictionary<string, SolidColorBrush> cache = new Dictionary<string, SolidColorBrush>();

        // ---- colour themes: the ring's colours, the accent and the backdrop of each, over the palette above. "d:" keys are dark-only,
        // "l:" light-only; plain keys both. (id, name to show) in the order Settings shows them.
        public static string Theme = "default";
        public static readonly string[][] Themes = {
            new[] { "default", "Default" }, new[] { "ocean", "Ocean" }, new[] { "forest", "Forest" }, new[] { "sunset", "Sunset" },
            new[] { "berry", "Berry" }, new[] { "console", "Console white" }, new[] { "handheld", "Handheld red" } };
        static readonly Dictionary<string, Dictionary<string, string>> themes = new Dictionary<string, Dictionary<string, string>> {
            { "default", new Dictionary<string, string>() },
            { "ocean", new Dictionary<string, string> {
                {"ring1","#00b4d8"},{"ring2","#0077b6"},{"ring3","#48cae4"},{"accent","#0077b6"},{"l:accentText","#005f8f"},{"d:accentText","#5fd0f2"},
                {"l:navActive","#dff3fb"},{"d:navActive","#12384a"},{"l:bubble1","#90e0ef"},{"l:bubble2","#48cae4"},{"l:bubble3","#caf0f8"},
                {"d:bubble1","#0b4f6c"},{"d:bubble2","#0a6a8a"},{"d:bubble3","#1d4e63"},{"l:bgTop","#e6f6fb"},{"l:bgBottom","#eef4fb"},{"d:bgTop","#0f1d26"},{"d:bgBottom","#0e1a24"} } },
            { "forest", new Dictionary<string, string> {
                {"ring1","#2ecc71"},{"ring2","#16a085"},{"ring3","#a3d977"},{"accent","#16a085"},{"l:accentText","#0e7a63"},{"d:accentText","#5fe0b4"},
                {"l:navActive","#dff5ea"},{"d:navActive","#173b2b"},{"l:bubble1","#a8e6cf"},{"l:bubble2","#dcedc1"},{"l:bubble3","#ffd3b6"},
                {"d:bubble1","#1e6b4f"},{"d:bubble2","#3d5e2a"},{"d:bubble3","#5e4630"},{"l:bgTop","#eaf7f0"},{"l:bgBottom","#f3f8ec"},{"d:bgTop","#111f19"},{"d:bgBottom","#161d14"} } },
            { "sunset", new Dictionary<string, string> {
                {"ring1","#ff9a3c"},{"ring2","#ff5e62"},{"ring3","#ffc94d"},{"accent","#e8590c"},{"l:accentText","#c2410c"},{"d:accentText","#ffb37a"},
                {"l:navActive","#fff0e3"},{"d:navActive","#3d2412"},{"l:bubble1","#ffd3a5"},{"l:bubble2","#fd9e9e"},{"l:bubble3","#ffe8a3"},
                {"d:bubble1","#7a4520"},{"d:bubble2","#7a2f35"},{"d:bubble3","#6b5520"},{"l:bgTop","#fff3ea"},{"l:bgBottom","#fdf0f3"},{"d:bgTop","#21160f"},{"d:bgBottom","#221318"} } },
            { "berry", new Dictionary<string, string> {
                {"ring1","#b15cff"},{"ring2","#ff4fa3"},{"ring3","#7c5cff"},{"accent","#9b3fd6"},{"l:accentText","#7a2fb0"},{"d:accentText","#d6a2ff"},
                {"l:navActive","#f3e6fb"},{"d:navActive","#2f1f40"},{"l:bubble1","#e0b3ff"},{"l:bubble2","#ffb3d9"},{"l:bubble3","#c3b3ff"},
                {"d:bubble1","#5a2d7a"},{"d:bubble2","#7a2d5a"},{"d:bubble3","#3d2d7a"},{"l:bgTop","#f6eefb"},{"l:bgBottom","#fbeef5"},{"d:bgTop","#1b1426"},{"d:bgBottom","#241424"} } },
            { "console", new Dictionary<string, string> {
                {"ring1","#3dbdd6"},{"ring2","#2fb4cc"},{"ring3","#9fdde8"},{"accent","#2fb4cc"},{"l:accentText","#1f8fa5"},{"d:accentText","#7fdcec"},
                {"l:navActive","#e3f6f9"},{"d:navActive","#163a42"},{"l:bubble1","#d7e3e6"},{"l:bubble2","#c8f0f6"},{"l:bubble3","#eef1f0"},
                {"d:bubble1","#2c3a3e"},{"d:bubble2","#1d4a52"},{"d:bubble3","#2a3134"},{"l:bgTop","#ffffff"},{"l:bgBottom","#eef1f0"},{"d:bgTop","#1d2326"},{"d:bgBottom","#171c1f"} } },
            { "handheld", new Dictionary<string, string> {
                {"ring1","#e4002b"},{"ring2","#ff5a5f"},{"ring3","#ff9aa2"},{"accent","#d6394b"},{"l:accentText","#c9283c"},{"d:accentText","#ff8a96"},
                {"l:navActive","#fde8ea"},{"d:navActive","#4a1c24"},{"l:bubble1","#ffd1d6"},{"l:bubble2","#f0f0f0"},{"l:bubble3","#ffe3e6"},
                {"d:bubble1","#5e1d27"},{"d:bubble2","#3a3a3a"},{"d:bubble3","#4a2a2e"},{"l:bgTop","#ffffff"},{"l:bgBottom","#f6eff0"},{"d:bgTop","#1f1517"},{"d:bgBottom","#1a1416"} } },
        };

        public static Color C(string key)
        {
            string hex;
            Dictionary<string, string> t;
            if (!themes.TryGetValue(Theme, out t)) t = themes["default"];
            if (!t.TryGetValue((Dark ? "d:" : "l:") + key, out hex) && !t.TryGetValue(key, out hex))
                if (!(Dark ? dark : light).TryGetValue(key, out hex)) hex = "#ff00ff";
            return (Color)ColorConverter.ConvertFromString(hex);
        }

        // a theme's two colours, for its swatch in Settings
        public static Brush Swatch(string theme)
        {
            var keep = Theme; Theme = theme;
            var g = new LinearGradientBrush(C("ring1"), C("ring2"), 45);
            Theme = keep;
            g.Freeze();
            return g;
        }

        public static SolidColorBrush B(string key)
        {
            var k = (Dark ? "d" : "l") + Theme + key;
            SolidColorBrush b;
            if (!cache.TryGetValue(k, out b)) { b = new SolidColorBrush(C(key)); b.Freeze(); cache[k] = b; }
            return b;
        }

        public static LinearGradientBrush Ring(bool three)
        {
            var g = new LinearGradientBrush { StartPoint = new Point(0, 0.5), EndPoint = new Point(1, 0.5) };
            g.GradientStops.Add(new GradientStop(C("ring1"), 0));
            g.GradientStops.Add(new GradientStop(C("ring2"), three ? 0.5 : 1));
            if (three) g.GradientStops.Add(new GradientStop(C("ring3"), 1));
            g.Freeze();
            return g;
        }

        public static FontFamily Font = new FontFamily("Segoe UI");
        public static FontFamily Display = new FontFamily("Segoe UI");
        public static readonly FontFamily Mono = new FontFamily("Cascadia Mono, Consolas");
        public static readonly FontFamily Icons = new FontFamily("Segoe Fluent Icons, Segoe MDL2 Assets");

        public static void PickFonts()
        {
            var names = new HashSet<string>();
            foreach (var f in Fonts.SystemFontFamilies) names.Add(f.Source);
            if (names.Contains("Segoe UI Variable Text")) Font = new FontFamily("Segoe UI Variable Text");
            if (names.Contains("Segoe UI Variable Display")) Display = new FontFamily("Segoe UI Variable Display");
        }
    }

    public static class Ui
    {
        public static Action<string> Sound = s => { };  // App.playSound, set by the window

        public static Visibility Vis(bool on) { return on ? Visibility.Visible : Visibility.Collapsed; }

        public static TextBlock Text(string text, double size, string color, FontWeight? weight = null, bool display = false, bool wrap = true)
        {
            var t = new TextBlock { Text = text ?? "", FontSize = size, Foreground = Pal.B(color), FontFamily = display ? Pal.Display : Pal.Font };
            if (weight.HasValue) t.FontWeight = weight.Value;
            if (wrap) t.TextWrapping = TextWrapping.Wrap; else t.TextTrimming = TextTrimming.CharacterEllipsis;
            return t;
        }

        // ---- motion: short, eased, and off with Light effects (Motion false), as nothing moves then
        public static bool Motion = true;

        static System.Windows.Media.Animation.DoubleAnimation Ease(double from, double to, int ms, System.Windows.Media.Animation.IEasingFunction ease = null)
        {
            return new System.Windows.Media.Animation.DoubleAnimation(from, to, TimeSpan.FromMilliseconds(ms))
            {
                EasingFunction = ease ?? new System.Windows.Media.Animation.CubicEase { EasingMode = System.Windows.Media.Animation.EasingMode.EaseOut }
            };
        }

        // something new coming in: from (dx, dy) away and transparent, to its place
        public static void Enter(UIElement el, double dx, double dy, int ms = 280)
        {
            if (!Motion || el == null) return;
            var move = new TranslateTransform(dx, dy);
            el.RenderTransform = move;
            el.BeginAnimation(UIElement.OpacityProperty, Ease(0, 1, ms));
            if (dx != 0) move.BeginAnimation(TranslateTransform.XProperty, Ease(dx, 0, ms));
            if (dy != 0) move.BeginAnimation(TranslateTransform.YProperty, Ease(dy, 0, ms));
        }

        // a card popping up: slightly small and transparent to its size
        public static void Pop(FrameworkElement el, int ms = 220)
        {
            if (!Motion || el == null) return;
            var scale = new ScaleTransform(0.94, 0.94);
            el.RenderTransformOrigin = new Point(0.5, 0.5);
            el.RenderTransform = scale;
            var back = new System.Windows.Media.Animation.BackEase { Amplitude = 0.35, EasingMode = System.Windows.Media.Animation.EasingMode.EaseOut };
            scale.BeginAnimation(ScaleTransform.ScaleXProperty, Ease(0.94, 1, ms, back));
            scale.BeginAnimation(ScaleTransform.ScaleYProperty, Ease(0.94, 1, ms, back));
            el.BeginAnimation(UIElement.OpacityProperty, Ease(0, 1, ms));
        }

        // a dock tile rising to (or sinking from) its chosen place, with a little bounce
        public static void Lift(UIElement el, double from, double to, int ms = 340)
        {
            var move = new TranslateTransform(0, to);
            el.RenderTransform = move;
            if (!Motion || from == to) return;
            move.BeginAnimation(TranslateTransform.YProperty, Ease(from, to, ms,
                new System.Windows.Media.Animation.BackEase { Amplitude = 0.5, EasingMode = System.Windows.Media.Animation.EasingMode.EaseOut }));
        }

        // an icon from Windows' own icon font, centred
        public static TextBlock Icon(string glyph, double size, string color)
        {
            return new TextBlock { Text = glyph, FontFamily = Pal.Icons, FontSize = size, Foreground = Pal.B(color),
                                   HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center };
        }

        public static Border Glass(double radius, bool strong, bool shadow = true)
        {
            var b = new Border
            {
                CornerRadius = new CornerRadius(radius), Background = Pal.B(strong ? "glassStrong" : "glass"),
                BorderBrush = Pal.B("glassLine"), BorderThickness = new Thickness(1.5)
            };
            if (shadow) b.Effect = new DropShadowEffect { Color = Colors.Black, Opacity = Pal.Dark ? 0.4 : 0.12, BlurRadius = 22, ShadowDepth = 4, Direction = 270 };
            return b;
        }

        // ---- a pill: primary (filled with the ring's colours), secondary, danger, ghost (text only) or chip (one choice of several)
        public static Button Pill(string text, string tone, Action click, bool compact = false, bool selected = false, string sound = null)
        {
            var b = new Button { Content = text, Cursor = Cursors.Hand, Focusable = true, MinWidth = compact ? 56 : 88, Height = compact ? 34 : 44,
                                 Padding = new Thickness(compact ? 13 : 18, 0, compact ? 13 : 18, 0), FontFamily = Pal.Display,
                                 FontSize = compact ? 14 : 16, FontWeight = FontWeights.Bold };
            b.SetValue(AutomationProperties.NameProperty, text);
            bool filled = tone == "primary";
            Brush back = filled ? (Brush)Pal.Ring(false) : tone == "danger" ? Pal.B("dangerBg") : tone == "ghost" ? Brushes.Transparent
                       : tone == "chip" && selected ? Pal.B("glassStrong") : Pal.B("glass");
            Brush edge = filled || tone == "danger" || tone == "ghost" ? Brushes.Transparent : tone == "chip" && selected ? (Brush)Pal.Ring(true) : Pal.B("glassLine");
            b.Foreground = filled ? Brushes.White : tone == "danger" ? Pal.B("dangerFg") : tone == "ghost" ? Pal.B("accentText") : Pal.B("text");
            var t = new ControlTemplate(typeof(Button));
            var bd = new FrameworkElementFactory(typeof(Border), "bd");
            bd.SetValue(Border.CornerRadiusProperty, new CornerRadius(compact ? 17 : 22));
            bd.SetValue(Border.BackgroundProperty, back);
            bd.SetValue(Border.BorderBrushProperty, edge);
            bd.SetValue(Border.BorderThicknessProperty, new Thickness(tone == "chip" && selected ? 3 : 1.5));
            bd.SetValue(Border.PaddingProperty, new TemplateBindingExtension(Control.PaddingProperty));
            var cp = new FrameworkElementFactory(typeof(ContentPresenter));
            cp.SetValue(ContentPresenter.HorizontalAlignmentProperty, HorizontalAlignment.Center);
            cp.SetValue(ContentPresenter.VerticalAlignmentProperty, VerticalAlignment.Center);
            bd.AppendChild(cp);
            t.VisualTree = bd;
            var over = new Trigger { Property = UIElement.IsMouseOverProperty, Value = true };
            if (!filled && tone != "danger") over.Setters.Add(new Setter(Border.BackgroundProperty, tone == "ghost" ? Pal.B("hover") : Pal.B("glassStrong"), "bd"));
            else over.Setters.Add(new Setter(UIElement.OpacityProperty, 0.88));
            var focus = new Trigger { Property = UIElement.IsKeyboardFocusedProperty, Value = true };
            focus.Setters.Add(new Setter(Border.BorderBrushProperty, Pal.Ring(true), "bd"));
            focus.Setters.Add(new Setter(Border.BorderThicknessProperty, new Thickness(3), "bd"));
            var pressed = new Trigger { Property = ButtonBase.IsPressedProperty, Value = true };
            pressed.Setters.Add(new Setter(UIElement.RenderTransformProperty, new ScaleTransform(0.96, 0.96)));
            var off = new Trigger { Property = UIElement.IsEnabledProperty, Value = false };
            off.Setters.Add(new Setter(UIElement.OpacityProperty, 0.45));
            t.Triggers.Add(over); t.Triggers.Add(focus); t.Triggers.Add(pressed); t.Triggers.Add(off);
            b.Template = t;
            b.RenderTransformOrigin = new Point(0.5, 0.5);
            b.FocusVisualStyle = null;
            var snd = sound ?? (tone == "danger" ? "back" : "select");
            b.Click += (s, e) => { if (snd.Length > 0) Sound(snd); if (click != null) click(); };
            b.GotKeyboardFocus += (s, e) => Sound("move");
            return b;
        }

        public static FrameworkElement Toggle(bool on, Action<bool> toggled, string name)
        {
            var track = new Border { Width = 54, Height = 30, CornerRadius = new CornerRadius(15), Cursor = Cursors.Hand, Focusable = true,
                                     Background = on ? (Brush)Pal.Ring(false) : Pal.B("track"), VerticalAlignment = VerticalAlignment.Center };
            track.SetValue(AutomationProperties.NameProperty, name);
            var knob = new Ellipse { Width = 24, Height = 24, Fill = Brushes.White, HorizontalAlignment = on ? HorizontalAlignment.Right : HorizontalAlignment.Left,
                                     Margin = new Thickness(3), Effect = new DropShadowEffect { Opacity = 0.2, BlurRadius = 4, ShadowDepth = 1 } };
            track.Child = knob;
            Action flip = () => { Sound("select"); toggled(!on); };
            track.MouseLeftButtonUp += (s, e) => flip();
            track.KeyDown += (s, e) => { if (e.Key == Key.Space || e.Key == Key.Enter) { flip(); e.Handled = true; } };
            return track;
        }

        public static Border Badge(string text, string tone)
        {
            string bg = tone == "ok" ? "okBg" : tone == "warn" ? "warnBg" : tone == "bad" ? "dangerBg" : tone == "info" ? "navActive" : "idleBg";
            string fg = tone == "ok" ? "okFg" : tone == "warn" ? "warnFg" : tone == "bad" ? "dangerFg" : tone == "info" ? "accentText" : "idleFg";
            return new Border { CornerRadius = new CornerRadius(12), Background = Pal.B(bg), Padding = new Thickness(9, 3, 9, 3), Margin = new Thickness(0, 0, 6, 6),
                                HorizontalAlignment = HorizontalAlignment.Left, Child = Text(text, 12, fg, FontWeights.Bold, false, false) };
        }

        public static string StatusTone(string st) { return st == "Complete" || st == "Plays" ? "ok" : st == "Limited" ? "warn" : "idle"; }

        // ---- pictures: data: URLs, file: URLs and paths, decoded off the window's thread and kept
        static readonly Dictionary<string, ImageSource> pictures = new Dictionary<string, ImageSource>();

        public static ImageSource Picture(string url, int width = 0)
        {
            if (string.IsNullOrEmpty(url)) return null;
            ImageSource got;
            lock (pictures) if (pictures.TryGetValue(url + "|" + width, out got)) return got;
            try
            {
                Stream data;
                if (url.StartsWith("data:")) data = new MemoryStream(Convert.FromBase64String(url.Substring(url.IndexOf(',') + 1)));
                else
                {
                    var path = url.StartsWith("file:") ? new Uri(url).LocalPath : url;
                    if (!File.Exists(path)) return null;
                    data = new MemoryStream(File.ReadAllBytes(path));
                }
                var img = new BitmapImage();
                img.BeginInit();
                img.StreamSource = data;
                img.CacheOption = BitmapCacheOption.OnLoad;
                if (width > 0) img.DecodePixelWidth = width;
                img.EndInit();
                img.Freeze();
                lock (pictures) pictures[url + "|" + width] = img;
                return img;
            }
            catch (Exception e)
            {
                Program.Log("picture could not be shown: " + url.Substring(0, Math.Min(80, url.Length)) + ": " + e.Message);
                return null;
            }
        }

        public static void Forget(string url) { lock (pictures) { var gone = new List<string>(); foreach (var k in pictures.Keys) if (k.StartsWith(url + "|")) gone.Add(k); foreach (var k in gone) pictures.Remove(k); } }

        // a picture with rounded corners, or the name on the ring's colours while there's none
        public static Border RoundImage(string url, double w, double h, double radius, string fallback, int decode = 0)
        {
            var b = new Border { Width = w, Height = h, CornerRadius = new CornerRadius(radius), Background = Pal.Ring(false), ClipToBounds = true };
            var label = Text(fallback, Math.Max(11, h / 10), "onAccent", FontWeights.Bold, true);
            label.Foreground = Brushes.White;
            label.VerticalAlignment = VerticalAlignment.Bottom;
            label.Margin = new Thickness(10);
            label.TextTrimming = TextTrimming.CharacterEllipsis;
            b.Child = label;
            if (string.IsNullOrEmpty(url)) return b;
            Action<ImageSource> show = img =>
            {
                if (img == null) return;
                b.Background = new ImageBrush(img) { Stretch = Stretch.UniformToFill };
                b.Child = null;
            };
            ImageSource known;
            lock (pictures) known = pictures.ContainsKey(url + "|" + decode) ? pictures[url + "|" + decode] : null;
            if (known != null || url.StartsWith("data:")) show(known ?? Picture(url, decode));
            else ThreadPool.QueueUserWorkItem(_ => { var img = Picture(url, decode); b.Dispatcher.BeginInvoke(new Action(() => show(img))); });
            return b;
        }

        // ---- a panel: a card of glass with a title and what it's for; returns where its content goes
        public static StackPanel Panel(Panel parent, string title, string sub, double padding = 22)
        {
            var g = new Grid { Margin = new Thickness(0, 0, 0, 18) };
            g.Children.Add(Glass(26, false));
            var col = new StackPanel { Margin = new Thickness(padding) };
            if (!string.IsNullOrEmpty(title)) col.Children.Add(Text(title, 20, "text", FontWeights.Bold, true));
            if (!string.IsNullOrEmpty(sub)) { var s = Text(sub, 13, "muted"); s.Margin = new Thickness(0, 4, 0, 6); col.Children.Add(s); }
            g.Children.Add(col);
            if (parent != null) parent.Children.Add(g);
            col.Tag = g;
            return col;
        }

        // a line in a panel: a dot, what it is, what's chosen, and controls on the right
        public static Grid Row(Panel parent, string title, string sub, string dot, bool line, params UIElement[] trailing)
        {
            var g = new Grid { MinHeight = 56 };
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            g.ColumnDefinitions.Add(new ColumnDefinition());
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            if (line) g.Children.Add(new Border { Height = 1, Background = Pal.B("line"), VerticalAlignment = VerticalAlignment.Top });
            if (!string.IsNullOrEmpty(dot))
            {
                var d = new Ellipse { Width = 12, Height = 12, Margin = new Thickness(0, 0, 12, 0), Stroke = Brushes.White, StrokeThickness = 2,
                                      Fill = dot == "ok" ? Pal.B("okDot") : dot == "bad" ? Pal.B("red") : Pal.B("track"), VerticalAlignment = VerticalAlignment.Center };
                g.Children.Add(d);
            }
            var col = new StackPanel { VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 10, 12, 10) };
            col.Children.Add(Text(title, 15, "text", FontWeights.Bold, true));
            if (!string.IsNullOrEmpty(sub)) col.Children.Add(Text(sub, 13, "muted"));
            Grid.SetColumn(col, 1);
            g.Children.Add(col);
            var trail = new WrapPanel { VerticalAlignment = VerticalAlignment.Center, HorizontalAlignment = HorizontalAlignment.Right };
            foreach (var t in trailing) if (t != null) { var fe = t as FrameworkElement; if (fe != null) fe.Margin = new Thickness(8, 4, 0, 4); trail.Children.Add(t); }
            Grid.SetColumn(trail, 2);
            g.Children.Add(trail);
            if (parent != null) parent.Children.Add(g);
            return g;
        }

        public static Grid Bar(double value, double height = 14)
        {
            var g = new Grid { Height = height };
            g.Children.Add(new Border { CornerRadius = new CornerRadius(height / 2), Background = Pal.B("track") });
            if (value > 0)
            {
                var fill = new Border { CornerRadius = new CornerRadius(height / 2), Background = Pal.Ring(false), HorizontalAlignment = HorizontalAlignment.Left };
                g.SizeChanged += (s, e) => fill.Width = Math.Max(height, g.ActualWidth * Math.Max(0, Math.Min(1, value)));
                g.Children.Add(fill);
            }
            return g;
        }

        public static TextBox Field(string text, string placeholder, double width, Action<string> changed = null)
        {
            var t = new TextBox { Text = text ?? "", Width = width, Height = 34, FontSize = 14, Padding = new Thickness(12, 0, 12, 0), VerticalContentAlignment = VerticalAlignment.Center,
                                  Foreground = Pal.B("text"), Background = Pal.B("glass"), BorderBrush = Pal.B("glassLine"), BorderThickness = new Thickness(1.5), CaretBrush = Pal.B("text") };
            t.SetValue(AutomationProperties.NameProperty, placeholder);
            var tpl = new ControlTemplate(typeof(TextBox));
            var bd = new FrameworkElementFactory(typeof(Border), "bd");
            bd.SetValue(Border.CornerRadiusProperty, new CornerRadius(17));
            bd.SetValue(Border.BackgroundProperty, new TemplateBindingExtension(Control.BackgroundProperty));
            bd.SetValue(Border.BorderBrushProperty, new TemplateBindingExtension(Control.BorderBrushProperty));
            bd.SetValue(Border.BorderThicknessProperty, new TemplateBindingExtension(Control.BorderThicknessProperty));
            var host = new FrameworkElementFactory(typeof(Grid));
            var ph = new FrameworkElementFactory(typeof(TextBlock), "ph");
            ph.SetValue(TextBlock.TextProperty, placeholder);
            ph.SetValue(TextBlock.ForegroundProperty, Pal.B("muted"));
            ph.SetValue(FrameworkElement.MarginProperty, new Thickness(14, 0, 0, 0));
            ph.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center);
            ph.SetValue(UIElement.IsHitTestVisibleProperty, false);
            ph.SetValue(UIElement.VisibilityProperty, Visibility.Collapsed);
            var sv = new FrameworkElementFactory(typeof(ScrollViewer), "PART_ContentHost");
            sv.SetValue(FrameworkElement.MarginProperty, new Thickness(10, 0, 10, 0));
            sv.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center);
            host.AppendChild(ph);
            host.AppendChild(sv);
            bd.AppendChild(host);
            tpl.VisualTree = bd;
            var empty = new Trigger { Property = TextBox.TextProperty, Value = "" };
            empty.Setters.Add(new Setter(UIElement.VisibilityProperty, Visibility.Visible, "ph"));
            var foc = new Trigger { Property = UIElement.IsKeyboardFocusWithinProperty, Value = true };
            foc.Setters.Add(new Setter(Border.BorderBrushProperty, Pal.B("ring2"), "bd"));
            tpl.Triggers.Add(empty);
            tpl.Triggers.Add(foc);
            t.Template = tpl;
            if (changed != null) t.TextChanged += (s, e) => changed(t.Text);
            return t;
        }

        public static ComboBox Combo(IEnumerable<string> items, int index, Action<int> chosen, double width = 200)
        {
            var c = new ComboBox { Width = width, Height = 32, VerticalContentAlignment = VerticalAlignment.Center, FontSize = 13 };
            foreach (var i in items) c.Items.Add(i);
            c.SelectedIndex = index;
            c.SelectionChanged += (s, e) => { if (c.IsDropDownOpen || c.IsKeyboardFocusWithin) chosen(c.SelectedIndex); };
            c.DropDownClosed += (s, e) => { };
            return c;
        }

        public static Slider Slider(double value, Action<int> moved)
        {
            var s = new Slider { Minimum = 0, Maximum = 100, SmallChange = 5, LargeChange = 10, TickFrequency = 5, IsSnapToTickEnabled = true, Value = value, Margin = new Thickness(0, 4, 0, 8) };
            s.AddHandler(Thumb.DragCompletedEvent, new DragCompletedEventHandler((o, e) => moved((int)s.Value)));
            s.PreviewMouseLeftButtonUp += (o, e) => moved((int)s.Value);
            s.KeyUp += (o, e) => moved((int)s.Value);
            return s;
        }

        public static Brush Backdrop()
        {
            var g = new LinearGradientBrush { StartPoint = new Point(0, 0), EndPoint = new Point(0, 1) };
            g.GradientStops.Add(new GradientStop(Pal.C("bgTop"), 0));
            g.GradientStops.Add(new GradientStop(Pal.C("bgBottom"), 1));
            g.Freeze();
            return g;
        }

        // a soft colour behind the glass, as Main.qml's bubbles (a radial fade: no blur effect to draw)
        public static Ellipse Bubble(string color, double size)
        {
            var c = Pal.C(color);
            var g = new RadialGradientBrush();
            g.GradientStops.Add(new GradientStop(Color.FromArgb(150, c.R, c.G, c.B), 0));
            g.GradientStops.Add(new GradientStop(Color.FromArgb(70, c.R, c.G, c.B), 0.55));
            g.GradientStops.Add(new GradientStop(Color.FromArgb(0, c.R, c.G, c.B), 1));
            return new Ellipse { Width = size, Height = size, Fill = g, IsHitTestVisible = false };
        }
    }

    // keeps controls' accessible names (screen readers) as Main.qml's Accessible.name
    public static class AutomationProperties
    {
        public static readonly DependencyProperty NameProperty = System.Windows.Automation.AutomationProperties.NameProperty;
    }
}

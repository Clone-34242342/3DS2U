// The 3DS2U window in C# (WPF): Main.qml's layout and pages, drawn by Windows' own WPF instead of Qt Quick. What it shows and does
// comes from the Builder's Python side (Bridge, service.py). Each part of a page is a section that is drawn again when one of the properties
// it reads changes, as a QML binding would.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Shapes;
using System.Windows.Threading;

namespace BuilderWindow
{
    public static class Program
    {
        public static string LogFile = System.IO.Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "3DS2U", "window-cs.log");

        public static void Log(string line)
        {
            try
            {
                Directory.CreateDirectory(System.IO.Path.GetDirectoryName(LogFile));
                File.AppendAllText(LogFile, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff ") + line + Environment.NewLine);
            }
            catch (Exception) { }
        }

        public static string StartPage = "games", StartGame = "", StartTab = "", StartCard = "";

        [STAThread]
        public static void Main(string[] args)
        {
            for (int i = 0; i + 1 < args.Length; i++) {
                if (args[i] == "--page") StartPage = args[i + 1];  // for testing: open on this page, with this game and tab
                if (args[i] == "--open") StartGame = args[i + 1];
                if (args[i] == "--tab") StartTab = args[i + 1];
                if (args[i] == "--card") StartCard = args[i + 1];
            }
            try { if (File.Exists(LogFile) && new FileInfo(LogFile).Length > 2000000) File.Delete(LogFile); } catch (Exception) { }
            Log("---- the C# window starts, " + Environment.OSVersion + ", WPF render tier " + (System.Windows.Media.RenderCapability.Tier >> 16));
            var app = new Application { ShutdownMode = ShutdownMode.OnMainWindowClose };
            app.DispatcherUnhandledException += (s, e) => { Log("error: " + e.Exception); e.Handled = true; };
            Pal.PickFonts();
            var w = new MainWindow();
            app.Run(w);
            Log("the C# window closed");
        }
    }

    public partial class MainWindow : Window
    {
        readonly Bridge app;
        string page = Program.StartPage;
        bool shownSent, rendered;
        Grid root, backdrop, frame, dialogLayer, dropLayer;
        ContentControl pageHost;
        ScrollViewer pageScroll;
        readonly Dictionary<string, List<Action>> globalDeps = new Dictionary<string, List<Action>>();
        Dictionary<string, List<Action>> pageDeps = new Dictionary<string, List<Action>>();
        static readonly string[] Busy = { "building", "queueRunning", "updateState" };

        public MainWindow()
        {
            Title = "3DS2U";
            Width = 1280; Height = 720; MinWidth = 960; MinHeight = 540;
            var area = SystemParameters.WorkArea;
            Width = Math.Min(1280, Math.Min(area.Width * 0.9, area.Height * 0.9 * 16 / 9));
            Height = Width * 9 / 16;
            WindowStartupLocation = WindowStartupLocation.CenterScreen;
            FontFamily = Pal.Font;
            UseLayoutRounding = true;
            TextOptions.SetTextFormattingMode(this, TextFormattingMode.Display);
            AllowDrop = true;
            app = new Bridge(Dispatcher);
            app.Changed += Changed;
            app.Signal += (name, args) =>
            {
                if (name == "destWanted") { gameTab = "dest"; Go("game"); }
                if (name == "buildEnded") BuildEnded();  // Extras.cs: a card at the screen's corner, with what to do next
                if (name == "handedOver") { Program.Log("a newer version opened in this one's place"); closing = true; Close(); }  // service.handed_over
            };
            app.Ask = AskDialog;
            app.Died += tail =>
            {
                if (closing) return;
                if (app.S("updateState") == "restarting") { closing = true; Close(); return; }  // the new version's window has opened
                ShowFatal("The Builder's engine stopped.", tail);
            };
            Ui.Sound = s => { if (app.Ready) app.Call("playSound", s); };
            root = new Grid();
            Content = root;
            Background = Ui.Backdrop();
            var wait = Ui.Text("3DS2U", 30, "text", FontWeights.Black, true);
            wait.HorizontalAlignment = HorizontalAlignment.Center; wait.VerticalAlignment = VerticalAlignment.Center;
            root.Children.Add(wait);
            ContentRendered += (s, e) => { Program.Log("the window drew its first frame"); rendered = true; MaybeShown(); };
            Loaded += (s, e) =>
            {
                if (!app.Start()) ShowFatal(app.StartError, "");
                else Program.Log("engine: " + app.Engine);
            };
            Closing += (s, e) => { closing = true; if (toast != null) toast.Close(); app.Quit(); };
            PreviewKeyDown += KeyPressed;
            DragEnter += (s, e) => { if (dropLayer != null && e.Data.GetDataPresent(DataFormats.FileDrop) && !IsBusy()) dropLayer.Visibility = Visibility.Visible; };
            DragLeave += (s, e) => { if (dropLayer != null) dropLayer.Visibility = Visibility.Collapsed; };
            Drop += (s, e) =>
            {
                if (dropLayer != null) dropLayer.Visibility = Visibility.Collapsed;
                var files = e.Data.GetData(DataFormats.FileDrop) as string[];
                if (files == null || IsBusy()) return;
                app.CallThen("dropFiles", r => { if (app.B("hasGame") && page != "builds") Go("game"); }, new object[] { files });
            };
            var clock = new DispatcherTimer { Interval = TimeSpan.FromSeconds(5) };
            clock.Tick += (s, e) => Fire(globalDeps, new[] { "_clock" });
            clock.Start();
        }

        bool closing;

        void MaybeShown()
        {
            if (shownSent || !rendered || !app.Ready) return;
            shownSent = true;
            app.Shown();
            if (Program.StartCard == "toast") BuildEnded(true);
            else if (Program.StartCard == "wizard") OpenWizard();
            else if (Program.StartCard == "report" && app.L("history").Length > 0) OpenPlayReport(0, Conv.F(app.L("history")[0], "name"));
            else if (!prefs.SetupDone && MissingFiles()) OpenWizard();  // a first start: the files a build needs, step by step
            if (Program.StartTab.Length > 0) gameTab = Program.StartTab;
            if (Program.StartGame.Length > 0) app.Call("openRecent", Program.StartGame);  // App.windowShown: the sounds start, and a release looks for updates
        }

        void ShowFatal(string what, string detail)
        {
            Program.Log("fatal: " + what + "\n" + detail);
            root.Children.Clear();
            var col = new StackPanel { MaxWidth = 760, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(30) };
            col.Children.Add(Ui.Text(what, 22, "text", FontWeights.Bold, true));
            if (!string.IsNullOrEmpty(detail))
                col.Children.Add(new TextBox { Text = detail, IsReadOnly = true, FontFamily = Pal.Mono, FontSize = 12, MaxHeight = 360, Margin = new Thickness(0, 12, 0, 12),
                                               VerticalScrollBarVisibility = ScrollBarVisibility.Auto, TextWrapping = TextWrapping.Wrap });
            col.Children.Add(Ui.Text("The window's log: " + Program.LogFile, 12, "muted"));
            root.Children.Add(col);
        }

        // ---- bindings: a section is drawn again when a property it reads changes
        void Changed(ICollection<string> names)
        {
            if (names.Contains("strings") || names.Contains("dark") || names.Contains("liteGraphics") || frame == null)
            {
                if (app.Ready) BuildAll();
                MaybeShown();
                return;
            }
            if (names.Contains("building") && app.B("building") && page != "builds") { Go("builds"); return; }
            Fire(globalDeps, names);
            Fire(pageDeps, names);
            if (wizardOpen && overlay != null && names.Any(n => WizardNames.Contains(n))) DrawOverlay();
        }

        static void Fire(Dictionary<string, List<Action>> deps, IEnumerable<string> names)
        {
            var run = new List<Action>();
            foreach (var n in names)
            {
                List<Action> acts;
                if (deps.TryGetValue(n, out acts)) foreach (var a in acts) if (!run.Contains(a)) run.Add(a);
            }
            foreach (var a in run) a();
        }

        static void On(Dictionary<string, List<Action>> deps, Action a, IEnumerable<string> names)
        {
            foreach (var n in names)
            {
                List<Action> acts;
                if (!deps.TryGetValue(n, out acts)) deps[n] = acts = new List<Action>();
                acts.Add(a);
            }
        }

        // a part of the window drawn by build, again whenever one of names changes (global: the frame; otherwise the page shown)
        ContentControl Section(Func<UIElement> build, params string[] names) { return Section(false, build, names); }

        ContentControl Section(bool global, Func<UIElement> build, params string[] names)
        {
            var host = new ContentControl { Focusable = false, IsTabStop = false };
            Action redo = () =>
            {
                try { host.Content = build(); }
                catch (Exception e) { Program.Log("drawing failed: " + e); host.Content = Ui.Text("(" + e.Message + ")", 12, "dangerFg"); }
            };
            redo();
            On(global ? globalDeps : pageDeps, redo, names);
            return host;
        }

        string tr(string s)
        {
            var strings = app.M("strings");
            object t;
            return strings != null && s != null && strings.TryGetValue(s, out t) && t is string && ((string)t).Length > 0 ? (string)t : s;
        }

        bool IsBusy() { return app.B("building") || app.B("queueRunning") || app.S("updateState") == "restarting"; }
        bool MissingFiles() { return !app.B("otpOk") || !app.B("sysOk") || (app.B("keysNeeded") && !app.B("keysOk")); }
        static string[] With(string[] a, params string[] b) { return a.Concat(b).ToArray(); }

        // ---- the whole window: drawn again when the language or light and dark change
        void BuildAll()
        {
            Pal.Dark = app.B("dark");
            Pal.Theme = prefs.Theme;
            Ui.Motion = !app.B("liteGraphics");
            Background = Ui.Backdrop();
            globalDeps.Clear();
            root.Children.Clear();
            Styles.Apply();
            backdrop = new Grid { IsHitTestVisible = false };
            if (!app.B("liteGraphics"))
            {
                AddBubbles(backdrop);
                backdrop.Children.Add(Section(true, BackArt, "hasGame", "hasArt", "artUrl", "tileUrl", "icon"));
            }
            root.Children.Add(backdrop);
            frame = new Grid();
            frame.RowDefinitions.Add(new RowDefinition { Height = new GridLength(96) });
            frame.RowDefinitions.Add(new RowDefinition());
            frame.RowDefinitions.Add(new RowDefinition { Height = new GridLength(104) });
            root.Children.Add(frame);
            var top = TopBar();
            frame.Children.Add(top);
            pageScroll = new ScrollViewer { VerticalScrollBarVisibility = ScrollBarVisibility.Visible, HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled, Focusable = false };
            pageScroll.PreviewMouseWheel += (s, e) =>
            {
                if (page != "games") return;
                pageScroll.ScrollToVerticalOffset(pageScroll.VerticalOffset - e.Delta * 1.8);
                e.Handled = true;
            };
            pageHost = new ContentControl { Focusable = false, IsTabStop = false };
            pageScroll.Content = pageHost;
            Grid.SetRow(pageScroll, 1);
            frame.Children.Add(pageScroll);
            var dock = Dock();
            Grid.SetRow(dock, 2);
            frame.Children.Add(dock);
            dropLayer = new Grid { Visibility = Visibility.Collapsed, IsHitTestVisible = false };
            dropLayer.Children.Add(new Border { BorderBrush = Pal.B("accent"), BorderThickness = new Thickness(4) });
            var dl = new Border { CornerRadius = new CornerRadius(28), Background = Pal.B("accent"), Padding = new Thickness(24, 14, 24, 14), HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center };
            dl.Child = Ui.Text(tr("Drop to add"), 16, "onAccent", FontWeights.SemiBold, false, false);
            dropLayer.Children.Add(dl);
            root.Children.Add(dropLayer);
            overlayLayer = new Grid { Visibility = Visibility.Collapsed };  // the window's own cards (Extras.cs), under the Builder's questions
            root.Children.Add(overlayLayer);
            DrawOverlay();
            root.Children.Add(Section(true, DialogLayer, "dialog"));
            ShowPage();
            Dispatcher.BeginInvoke(new Action(() => pageScroll.ScrollToTop()), DispatcherPriority.Loaded);  // not where WPF's first focus took it
        }

        // the open game's art behind everything: wide and soft, fading into the window's colour towards the bottom so the pages stay easy to read.
        // Decoded small and blurred once (BitmapCache): it costs nothing while the window is used.
        string backArtUrl;

        UIElement BackArt()
        {
            if (!app.B("hasGame")) { backArtUrl = null; return new Grid(); }
            var url = app.B("hasArt") && app.S("artUrl").Length > 0 ? app.S("artUrl") : app.S("tileUrl").Length > 0 ? app.S("tileUrl") : app.S("icon");
            var g = new Grid { ClipToBounds = true };
            var art = new Image { Stretch = Stretch.UniformToFill, Opacity = 0, HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Top,
                                  Effect = new System.Windows.Media.Effects.BlurEffect { Radius = 48, RenderingBias = System.Windows.Media.Effects.RenderingBias.Performance },
                                  CacheMode = new BitmapCache(), Margin = new Thickness(-60) };
            RenderOptions.SetBitmapScalingMode(art, BitmapScalingMode.HighQuality);
            g.Children.Add(art);
            var fade = new LinearGradientBrush { StartPoint = new Point(0, 0), EndPoint = new Point(0, 1) };
            var bottom = Pal.C("bgBottom");
            fade.GradientStops.Add(new GradientStop(Color.FromArgb(0, bottom.R, bottom.G, bottom.B), 0));
            fade.GradientStops.Add(new GradientStop(Color.FromArgb(120, bottom.R, bottom.G, bottom.B), 0.45));
            fade.GradientStops.Add(new GradientStop(Color.FromArgb(235, bottom.R, bottom.G, bottom.B), 1));
            g.Children.Add(new Border { Background = fade });
            bool same = url == backArtUrl;
            backArtUrl = url;
            double target = Pal.Dark ? 0.55 : 0.42;
            System.Threading.ThreadPool.QueueUserWorkItem(_ =>
            {
                var img = Ui.Picture(url, 160);
                Dispatcher.BeginInvoke(new Action(() =>
                {
                    art.Source = img;
                    if (same) art.Opacity = target;
                    else art.BeginAnimation(UIElement.OpacityProperty, new DoubleAnimation(0, target, TimeSpan.FromMilliseconds(500)));
                }));
            });
            return g;
        }

        void AddBubbles(Grid g)
        {
            var c = new Canvas();
            var specs = new[] { new { c = "bubble1", s = 520.0, x = 0.08, y = 0.18 }, new { c = "bubble2", s = 440.0, x = 0.78, y = 0.12 },
                                new { c = "bubble3", s = 380.0, x = 0.62, y = 0.78 }, new { c = "bubble1", s = 300.0, x = 0.28, y = 0.86 } };
            foreach (var b in specs)
            {
                var e = Ui.Bubble(b.c, b.s);
                var spec = b;
                c.Children.Add(e);
                SizeChanged += (s, a) => { Canvas.SetLeft(e, ActualWidth * spec.x - spec.s / 2); Canvas.SetTop(e, ActualHeight * spec.y - spec.s / 2); };
                Canvas.SetLeft(e, Width * spec.x - spec.s / 2); Canvas.SetTop(e, Height * spec.y - spec.s / 2);
            }
            g.Children.Add(c);
        }

        static readonly string[] PageOrder = { "games", "game", "builds", "compat", "settings", "help" };
        int slide;           // the next page comes in from the right (1) or the left (-1); 0 draws it in place
        string liftedFrom;   // the page whose dock tile sinks back as the new one rises

        void Go(string p)
        {
            if (p == page) { ShowPage(); return; }
            slide = Array.IndexOf(PageOrder, p) >= Array.IndexOf(PageOrder, page) ? 1 : -1;
            liftedFrom = page;
            Program.Log("page: " + page + " -> " + p);
            page = p;
            if (app.Ready) app.Call("playSound", "page");
            ShowPage();
            pageScroll.ScrollToTop();
            Fire(globalDeps, new[] { "_page" });
        }

        void ShowPage()
        {
            if (pageHost == null) return;
            pageDeps = new Dictionary<string, List<Action>>();
            var col = new StackPanel { MaxWidth = 1160, Margin = new Thickness(ActualWidth < 1100 ? 20 : 40, 14, ActualWidth < 1100 ? 20 : 40, 26) };
            switch (page)
            {
                case "game": GamePage(col); break;
                case "builds": BuildsPage(col); break;
                case "compat": CompatPage(col); break;
                case "settings": SettingsPage(col); break;
                case "help": HelpPage(col); break;
                default: GamesPage(col); break;
            }
            pageHost.Content = col;
            if (slide != 0) Ui.Enter(col, 46 * slide, 0);  // the new page slides in from the side the dock went
            slide = 0;
        }

        // each page's icon, from Windows' own icon font (Segoe Fluent Icons, Segoe MDL2 Assets on Windows 10)
        static string PageIcon(string id)
        {
            switch (id)
            {
                case "game": return "";     // a wrench: the builder at work
                case "builds": return "";   // a clock turning back: the running build, the queue and the history
                case "compat": return "";   // a tick in a circle
                case "settings": return ""; // a gear
                case "help": return "";     // a question mark in a circle
                default: return "";         // a game controller: your games
            }
        }

        string PageTitle()
        {
            switch (page)
            {
                case "game": return app.B("hasGame") ? app.S("gameName") : tr("Build a game");
                case "builds": return tr("Builds");
                case "compat": return tr("Compatibility");
                case "settings": return tr("Settings");
                case "help": return tr("Help");
                default: return tr("Your games");
            }
        }

        // ---- the bar on top: the logo and how many games, the page, whether the files are there, and the time
        UIElement TopBar()
        {
            var g = new Grid();
            var left = new Grid { Margin = new Thickness(18, 18, 0, 18), HorizontalAlignment = HorizontalAlignment.Left };
            left.Children.Add(Ui.Glass(30, true));
            var lr = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(15, 0, 15, 0), VerticalAlignment = VerticalAlignment.Center };
            var icon = Ui.Picture(app.S("appIcon"), 88);
            if (icon != null) lr.Children.Add(new Image { Source = icon, Width = 44, Height = 44, Margin = new Thickness(0, 0, 10, 0) });
            var brand = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 10, 0) };
            brand.Children.Add(Ui.Text("3DS", 22, "red", FontWeights.Black, true, false));
            brand.Children.Add(Ui.Text("2U", 22, "accentText", FontWeights.Black, true, false));
            lr.Children.Add(brand);
            lr.Children.Add(Section(true, () =>
            {
                int n = app.L("library").Length;
                return new Border { CornerRadius = new CornerRadius(14), Background = Pal.B("navActive"), Padding = new Thickness(9, 4, 9, 4), VerticalAlignment = VerticalAlignment.Center,
                                    Child = Ui.Text(n + " " + (n == 1 ? tr("game") : tr("games")), 13, "accentText", FontWeights.Bold, false, false) };
            }, "library"));
            left.Children.Add(lr);
            g.Children.Add(left);

            var mid = new Grid { Height = 68, Margin = new Thickness(0, 14, 0, 14), MaxWidth = 560, MinWidth = 260, HorizontalAlignment = HorizontalAlignment.Center };
            mid.Children.Add(Ui.Glass(34, true));
            mid.Children.Add(Section(true, () =>
            {
                var row = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(22, 0, 22, 0) };
                var pageIcon = Ui.Icon(PageIcon(page), 24, "accentText");
                pageIcon.Margin = new Thickness(0, 2, 12, 0);
                row.Children.Add(pageIcon);
                row.Children.Add(Ui.Text(PageTitle(), 30, "text", FontWeights.Black, true, false));
                return row;
            }, "_page", "hasGame", "gameName"));
            g.Children.Add(mid);

            var right = new Grid { Margin = new Thickness(0, 18, 18, 18), HorizontalAlignment = HorizontalAlignment.Right };
            right.Children.Add(Ui.Glass(30, true));
            right.Children.Add(Section(true, () =>
            {
                var row = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(17, 0, 17, 0), VerticalAlignment = VerticalAlignment.Center };
                bool missing = MissingFiles();
                var state = new Border { Width = 34, Height = 34, CornerRadius = new CornerRadius(17), Background = Pal.B(missing ? "dangerBg" : "okBg"), Cursor = Cursors.Hand,
                                         ToolTip = missing ? tr("Some files are missing. Settings shows which.") : tr("Ready to build") };
                var mark = Ui.Text(missing ? "!" : "✓", 17, missing ? "dangerFg" : "okFg", FontWeights.Black, false, false);
                mark.HorizontalAlignment = HorizontalAlignment.Center; mark.VerticalAlignment = VerticalAlignment.Center;
                state.Child = mark;
                state.MouseLeftButtonUp += (s, e) => Go("settings");
                row.Children.Add(state);
                var now = DateTime.Now;
                var clock = Ui.Text(now.ToString("HH:mm") + "  |  " + now.ToString("dd/MM"), 24, "text", FontWeights.Black, true, false);
                clock.Margin = new Thickness(12, 0, 0, 0); clock.VerticalAlignment = VerticalAlignment.Center;
                row.Children.Add(clock);
                if (app.B("building"))
                {
                    var p = new Border { Width = 34, Height = 34, CornerRadius = new CornerRadius(17), Background = Pal.Ring(false), Margin = new Thickness(12, 0, 0, 0) };
                    var pt = Ui.Text(Math.Round(app.D("progress") * 100).ToString(), 12, "onAccent", FontWeights.Black, false, false);
                    pt.Foreground = Brushes.White; pt.HorizontalAlignment = HorizontalAlignment.Center; pt.VerticalAlignment = VerticalAlignment.Center;
                    p.Child = pt;
                    row.Children.Add(p);
                }
                return row;
            }, "otpOk", "sysOk", "keysNeeded", "keysOk", "building", "progress", "_clock"));
            g.Children.Add(right);
            return g;
        }

        // ---- the dock: the pages, with what the keys do on either side
        UIElement Dock()
        {
            var g = new Grid();
            var hintsL = Hints(new[] { "↵", tr("Select") }, new[] { "Tab", tr("Move") });
            hintsL.HorizontalAlignment = HorizontalAlignment.Left; hintsL.Margin = new Thickness(18, 0, 0, 0);
            var hintsR = Hints(new[] { "^O", tr("Add game") }, new[] { "F1", tr("Help") });
            hintsR.HorizontalAlignment = HorizontalAlignment.Right; hintsR.Margin = new Thickness(0, 0, 18, 0);
            SizeChanged += (s, e) => { hintsL.Visibility = hintsR.Visibility = Ui.Vis(ActualWidth >= 1100); };
            hintsL.Visibility = hintsR.Visibility = Ui.Vis(Width >= 1100);
            g.Children.Add(hintsL);
            g.Children.Add(hintsR);
            g.Children.Add(Section(true, () =>
            {
                var row = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center };
                var pages = new[] { new[] { "games", tr("Your games") }, new[] { "game", app.B("hasGame") ? app.S("gameName") : tr("Build a game") },
                                    new[] { "builds", tr("Builds") }, new[] { "compat", tr("Compatibility") },
                                    new[] { "settings", tr("Settings") }, new[] { "help", tr("Help") } };
                foreach (var p in pages)
                {
                    var id = p[0];
                    bool current = page == id;
                    var tile = new Grid { Width = 74, Height = 74, Margin = new Thickness(7, 12, 7, 0), Cursor = Cursors.Hand, Focusable = true, ToolTip = p[1] };
                    if (current) Ui.Lift(tile, liftedFrom != null ? 0 : -12, -12);  // the chosen tile rises with a little bounce
                    else if (id == liftedFrom) Ui.Lift(tile, -12, 0, 220);
                    tile.SetValue(AutomationProperties.NameProperty, p[1]);
                    tile.Children.Add(Ui.Glass(20, current));
                    if (current) tile.Children.Add(new Border { CornerRadius = new CornerRadius(20), BorderBrush = Pal.Ring(true), BorderThickness = new Thickness(3) });
                    var glyph = Ui.Icon(PageIcon(id), 30, current ? "accentText" : "muted");
                    glyph.HorizontalAlignment = HorizontalAlignment.Center; glyph.VerticalAlignment = VerticalAlignment.Center;
                    tile.Children.Add(glyph);
                    if (id == "builds" && (app.B("building") || app.D("queuePending") > 0))
                    {
                        int q = (int)app.D("queuePending");
                        var badge = new Border { MinWidth = 22, Height = 22, CornerRadius = new CornerRadius(11), Padding = new Thickness(6, 0, 6, 0), Background = Pal.Ring(false),
                                                 HorizontalAlignment = HorizontalAlignment.Right, VerticalAlignment = VerticalAlignment.Top, Margin = new Thickness(0, -4, -4, 0) };
                        var bt = Ui.Text(app.B("building") ? "●" + (q > 0 ? " +" + q : "") : q.ToString(), 11, "onAccent", FontWeights.Bold, false, false);
                        bt.Foreground = Brushes.White; bt.HorizontalAlignment = HorizontalAlignment.Center; bt.VerticalAlignment = VerticalAlignment.Center;
                        badge.Child = bt;
                        tile.Children.Add(badge);
                    }
                    tile.MouseLeftButtonUp += (s, e) => Go(id);
                    tile.KeyDown += (s, e) => { if (e.Key == Key.Enter || e.Key == Key.Space) { Go(id); e.Handled = true; } };
                    row.Children.Add(tile);
                }
                liftedFrom = null;  // each tile moves once a page change, not again at every redraw
                return row;
            }, "_page", "hasGame", "gameName", "building", "queuePending"));
            return g;
        }

        Grid Hints(params string[][] keys)
        {
            var g = new Grid { Height = 70, VerticalAlignment = VerticalAlignment.Center };
            g.Children.Add(Ui.Glass(22, true));
            var col = new StackPanel { Margin = new Thickness(16, 6, 16, 6), VerticalAlignment = VerticalAlignment.Center };
            foreach (var k in keys)
            {
                var r = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 2, 0, 2) };
                var cap = new Border { MinWidth = 26, Height = 26, CornerRadius = new CornerRadius(13), BorderBrush = Pal.B("text"), BorderThickness = new Thickness(2), Padding = new Thickness(5, 0, 5, 0) };
                var kt = Ui.Text(k[0], 11, "text", FontWeights.Bold, false, false);
                kt.HorizontalAlignment = HorizontalAlignment.Center; kt.VerticalAlignment = VerticalAlignment.Center;
                cap.Child = kt;
                r.Children.Add(cap);
                var l = Ui.Text(k[1], 16, "text", FontWeights.Bold, true, false);
                l.Margin = new Thickness(6, 0, 0, 0); l.VerticalAlignment = VerticalAlignment.Center;
                r.Children.Add(l);
                col.Children.Add(r);
            }
            g.Children.Add(col);
            return g;
        }

        // ---- a question or a message from the Builder (App.dialog), over the dimmed window
        Button yesPill, noPill;

        UIElement DialogLayer()
        {
            var d = app.M("dialog");
            yesPill = noPill = null;
            if (frame != null) frame.IsEnabled = d == null && overlay == null;  // the pages wait while a question or a card is open
            if (d == null) { dialogLayer = null; return new Grid { Visibility = Visibility.Collapsed }; }
            var layer = new Grid { Background = Pal.B("dim") };
            var card = new Border { MaxWidth = 620, Margin = new Thickness(24), CornerRadius = new CornerRadius(18), Background = Pal.B("panel"), BorderBrush = Pal.B("line"),
                                    BorderThickness = new Thickness(1), HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center, Padding = new Thickness(24, 20, 20, 18) };
            if (Pal.Dark) card.Background = Pal.B("bg");
            else card.Background = Brushes.White;
            var dock = new DockPanel { MaxHeight = Math.Max(260, ActualHeight * 0.8) };
            var head = new DockPanel { Margin = new Thickness(0, 0, 0, 12) };
            DockPanel.SetDock(head, System.Windows.Controls.Dock.Top);
            string tone = Conv.F(d, "tone");
            var dot = new Ellipse { Width = 10, Height = 10, Margin = new Thickness(0, 9, 10, 0), VerticalAlignment = VerticalAlignment.Top, Fill = Pal.B(tone == "warn" || tone == "error" ? "red" : "accent") };
            head.Children.Add(dot);
            head.Children.Add(Ui.Text(Conv.F(d, "title"), 20, "text", FontWeights.SemiBold, true));
            dock.Children.Add(head);
            var buttons = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 16, 0, 0) };
            DockPanel.SetDock(buttons, System.Windows.Controls.Dock.Bottom);
            if (Conv.F(d, "no").Length > 0) { noPill = Ui.Pill(Conv.F(d, "no"), "secondary", () => app.Call("answer", false)); noPill.Margin = new Thickness(0, 0, 8, 0); buttons.Children.Add(noPill); }
            yesPill = Ui.Pill(Conv.F(d, "yes").Length > 0 ? Conv.F(d, "yes") : "OK", "primary", () => app.Call("answer", true));
            buttons.Children.Add(yesPill);
            dock.Children.Add(buttons);
            var msg = new TextBox { Text = Conv.F(d, "message"), IsReadOnly = true, BorderThickness = new Thickness(0), Background = Brushes.Transparent, Foreground = Pal.B("muted"),
                                    FontSize = 14, TextWrapping = TextWrapping.Wrap, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, FontFamily = Pal.Font };
            dock.Children.Add(msg);
            card.Child = dock;
            layer.Children.Add(card);
            if (dialogLayer == null) { Ui.Enter(layer, 0, 0, 160); Ui.Pop(card); }  // a question coming up, not each one after it
            dialogLayer = layer;
            Dispatcher.BeginInvoke(new Action(() => { if (yesPill != null) yesPill.Focus(); }), DispatcherPriority.Input);
            return layer;
        }

        void KeyPressed(object sender, KeyEventArgs e)
        {
            if (dialogLayer != null)
            {
                if (e.Key == Key.Escape) { app.Call("answer", false); e.Handled = true; }
                else if ((e.Key == Key.Enter || e.Key == Key.Return) && (noPill == null || !noPill.IsKeyboardFocused)) { app.Call("answer", true); e.Handled = true; }
                return;
            }
            if (overlay != null)
            {
                if (e.Key == Key.Escape) { if (wizardOpen) EndWizard(); else CloseOverlay(); e.Handled = true; }
                return;
            }
            if (page == "games" && !(Keyboard.FocusedElement is System.Windows.Controls.TextBox)
                && !(Keyboard.FocusedElement is System.Windows.Controls.ComboBox))
            {
                if (e.Key == Key.Home) { pageScroll.ScrollToTop(); e.Handled = true; return; }
                if (e.Key == Key.End) { pageScroll.ScrollToBottom(); e.Handled = true; return; }
                if (e.Key == Key.PageUp) { pageScroll.PageUp(); e.Handled = true; return; }
                if (e.Key == Key.PageDown) { pageScroll.PageDown(); e.Handled = true; return; }
            }
            if (e.Key == Key.O && Keyboard.Modifiers == ModifierKeys.Control && !IsBusy())
            {
                app.CallThen("chooseGame", r => { if (app.B("hasGame")) Go("game"); });
                e.Handled = true;
            }
            else if (e.Key == Key.F1) { Go("help"); e.Handled = true; }
        }

        // ---- the Builder's questions: a file, a place to save, a folder or a line of text
        object AskDialog(Dictionary<string, object> q)
        {
            string kind = Conv.F(q, "kind"), title = Conv.F(q, "title");
            if (kind == "open" || kind == "save")
            {
                Microsoft.Win32.FileDialog d = kind == "open" ? (Microsoft.Win32.FileDialog)new Microsoft.Win32.OpenFileDialog() : new Microsoft.Win32.SaveFileDialog();
                d.Title = title;
                try { d.Filter = Conv.F(q, "filter"); } catch (ArgumentException) { d.Filter = "All files (*.*)|*.*"; }
                var start = kind == "open" ? Conv.F(q, "folder") : Conv.F(q, "path");
                if (kind == "save" && start.Length > 0) { d.FileName = System.IO.Path.GetFileName(start); start = System.IO.Path.GetDirectoryName(start) ?? ""; }
                if (start.Length > 0 && Directory.Exists(start)) d.InitialDirectory = start.Replace('/', '\\');
                return d.ShowDialog(this) == true ? d.FileName : "";
            }
            if (kind == "folder") return FolderPicker.Pick(this, title, Conv.F(q, "folder")) ?? "";
            if (kind == "text") return TextPrompt.Ask(this, title, Conv.F(q, "label"), Conv.F(q, "text"));
            return null;
        }
    }

    // the folder picker Windows' own Explorer-style dialog shows (IFileOpenDialog with FOS_PICKFOLDERS), not the old tree of folders
    public static class FolderPicker
    {
        [ComImport, Guid("DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7")] class FileOpenDialog { }
        [ComImport, Guid("43826d1e-e718-42ee-bc55-a1e261c37bfe"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IShellItem
        {
            void BindToHandler(IntPtr pbc, ref Guid bhid, ref Guid riid, out IntPtr ppv);
            void GetParent(out IShellItem ppsi);
            void GetDisplayName(uint sigdn, [MarshalAs(UnmanagedType.LPWStr)] out string name);
            void GetAttributes(uint mask, out uint attrs);
            void Compare(IShellItem psi, uint hint, out int order);
        }
        [ComImport, Guid("42f85136-db7e-439c-85f1-e4075d135fc8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IFileDialog
        {
            [PreserveSig] int Show(IntPtr parent);
            void SetFileTypes(uint count, IntPtr types);
            void SetFileTypeIndex(uint index);
            void GetFileTypeIndex(out uint index);
            void Advise(IntPtr events, out uint cookie);
            void Unadvise(uint cookie);
            void SetOptions(uint fos);
            void GetOptions(out uint fos);
            void SetDefaultFolder(IShellItem psi);
            void SetFolder(IShellItem psi);
            void GetFolder(out IShellItem psi);
            void GetCurrentSelection(out IShellItem psi);
            void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string name);
            void GetFileName([MarshalAs(UnmanagedType.LPWStr)] out string name);
            void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string title);
            void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string text);
            void SetFileNameLabel([MarshalAs(UnmanagedType.LPWStr)] string label);
            void GetResult(out IShellItem psi);
        }
        [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
        static extern void SHCreateItemFromParsingName(string path, IntPtr pbc, [MarshalAs(UnmanagedType.LPStruct)] Guid riid, out IShellItem item);

        public static string Pick(Window owner, string title, string start)
        {
            try
            {
                var d = (IFileDialog)new FileOpenDialog();
                d.SetOptions(0x20 | 0x40 | 0x800);  // PICKFOLDERS, FORCEFILESYSTEM, PATHMUSTEXIST
                d.SetTitle(title);
                if (!string.IsNullOrEmpty(start) && Directory.Exists(start))
                {
                    IShellItem item;
                    SHCreateItemFromParsingName(System.IO.Path.GetFullPath(start), IntPtr.Zero, typeof(IShellItem).GUID, out item);
                    d.SetFolder(item);
                }
                var handle = new System.Windows.Interop.WindowInteropHelper(owner).Handle;
                if (d.Show(handle) != 0) return null;
                IShellItem result;
                d.GetResult(out result);
                string path;
                result.GetDisplayName(0x80058000, out path);  // SIGDN_FILESYSPATH
                return path;
            }
            catch (Exception e)
            {
                Program.Log("folder picker: " + e.Message);
                var f = new System.Windows.Forms.FolderBrowserDialog { Description = title, SelectedPath = start ?? "" };
                return f.ShowDialog() == System.Windows.Forms.DialogResult.OK ? f.SelectedPath : null;
            }
        }
    }

    public static class TextPrompt
    {
        public static string Ask(Window owner, string title, string label, string text)
        {
            var w = new Window { Title = title, Owner = owner, Width = 520, SizeToContent = SizeToContent.Height, WindowStartupLocation = WindowStartupLocation.CenterOwner,
                                 ResizeMode = ResizeMode.NoResize, ShowInTaskbar = false, FontFamily = Pal.Font, Background = Brushes.White };
            var col = new StackPanel { Margin = new Thickness(20) };
            col.Children.Add(new TextBlock { Text = label, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 10), FontSize = 13 });
            var box = new TextBox { Text = text ?? "", FontSize = 14, Padding = new Thickness(6, 4, 6, 4) };
            col.Children.Add(box);
            var row = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 14, 0, 0) };
            var ok = new Button { Content = "OK", Width = 90, Height = 30, IsDefault = true, Margin = new Thickness(0, 0, 8, 0) };
            var cancel = new Button { Content = "Cancel", Width = 90, Height = 30, IsCancel = true };
            ok.Click += (s, e) => w.DialogResult = true;
            row.Children.Add(ok); row.Children.Add(cancel);
            col.Children.Add(row);
            w.Content = col;
            w.Loaded += (s, e) => { box.Focus(); box.SelectAll(); };
            return w.ShowDialog() == true ? box.Text : null;
        }
    }
}

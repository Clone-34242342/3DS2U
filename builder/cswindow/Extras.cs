// The C# window's own additions: its preferences (window-cs.json), a layer for its own cards over the pages, the setup wizard for the files a
// build needs, and "How did it play?", a filled-in playtest report on GitHub (App.reportPlay) the user checks and sends.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Shapes;

namespace BuilderWindow
{
    // what this window remembers for itself, beside the Builder's own settings.json
    public class Prefs
    {
        public string LibrarySort = "added", LibraryFilter = "all", Theme = "default";
        public bool SetupDone;
        public List<string> Favorites = new List<string>();  // game paths, starred in Your games

        static string Path { get { return System.IO.Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "3Dii U Builder", "window-cs.json"); } }

        public static Prefs Load()
        {
            var p = new Prefs();
            try
            {
                if (!File.Exists(Path)) return p;
                var d = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(Path));
                object v;
                if (d.TryGetValue("librarySort", out v) && v is string) p.LibrarySort = (string)v;
                if (d.TryGetValue("libraryFilter", out v) && v is string) p.LibraryFilter = (string)v;
                if (d.TryGetValue("setupDone", out v) && v is bool) p.SetupDone = (bool)v;
                if (d.TryGetValue("theme", out v) && v is string) p.Theme = (string)v;
                if (d.TryGetValue("favorites", out v) && v is System.Collections.ArrayList) p.Favorites = ((System.Collections.ArrayList)v).OfType<string>().ToList();
            }
            catch (Exception e) { Program.Log("window-cs.json unreadable: " + e.Message); }
            return p;
        }

        public void Save()
        {
            try
            {
                Directory.CreateDirectory(System.IO.Path.GetDirectoryName(Path));
                File.WriteAllText(Path, new JavaScriptSerializer().Serialize(new Dictionary<string, object> {
                    { "librarySort", LibrarySort }, { "libraryFilter", LibraryFilter }, { "setupDone", SetupDone }, { "theme", Theme },
                    { "favorites", Favorites } }));
            }
            catch (Exception e) { Program.Log("window-cs.json not saved: " + e.Message); }
        }
    }

    public partial class MainWindow
    {
        Prefs prefs = Prefs.Load();
        Grid overlayLayer;
        Func<UIElement> overlay;  // what the layer shows, drawn again with the window (language, light and dark)
        bool overlayEntered;

        // ---- the layer: a card of the window's own over the dimmed pages; the Builder's questions still come on top of it
        void ShowOverlay(Func<UIElement> card)
        {
            overlay = card;
            overlayEntered = false;
            DrawOverlay();
        }

        void CloseOverlay()
        {
            overlay = null;
            DrawOverlay();
        }

        void DrawOverlay()
        {
            if (overlayLayer == null) return;
            overlayLayer.Children.Clear();
            overlayLayer.Visibility = Ui.Vis(overlay != null);
            if (frame != null) frame.IsEnabled = overlay == null && app.M("dialog") == null;
            if (overlay == null) return;
            overlayLayer.Background = Pal.B("dim");
            var card = new Border { MaxWidth = 720, Margin = new Thickness(24), CornerRadius = new CornerRadius(22), Background = Pal.Dark ? Pal.B("bg") : Brushes.White,
                                    BorderBrush = Pal.B("line"), BorderThickness = new Thickness(1), Padding = new Thickness(28, 24, 28, 22),
                                    HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center,
                                    Effect = new System.Windows.Media.Effects.DropShadowEffect { BlurRadius = 30, ShadowDepth = 6, Opacity = 0.3, Direction = 270 } };
            card.Child = overlay();
            overlayLayer.Children.Add(card);
            if (!overlayEntered) { Ui.Pop(card); overlayEntered = true; }
        }

        // ================================================================ the setup wizard
        int wizardStep;
        static readonly string[] WizardSteps = { "welcome", "keys", "otp", "system", "dest", "done" };

        // the wizard shows whether each file is found: drawn again when one is (MainWindow.Changed)
        public static readonly string[] WizardNames = { "keysOk", "keysText", "keysNeeded", "otpOk", "otpText", "sysOk", "sysText", "cards", "target", "destText" };
        bool wizardOpen;

        void OpenWizard()
        {
            wizardStep = 0;
            wizardOpen = true;
            ShowOverlay(WizardCard);
        }

        void EndWizard()
        {
            wizardOpen = false;
            prefs.SetupDone = true;
            prefs.Save();
            CloseOverlay();
        }

        // drawn again when a file it shows is found, or the step changes
        UIElement WizardCard()
        {
            var col = new StackPanel { Width = 600 };
            var dots = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Center, Margin = new Thickness(0, 0, 0, 18) };
            for (int i = 0; i < WizardSteps.Length; i++)
                dots.Children.Add(new Border { Width = i == wizardStep ? 28 : 10, Height = 10, CornerRadius = new CornerRadius(5), Margin = new Thickness(4, 0, 4, 0),
                                               Background = i == wizardStep ? (Brush)Pal.Ring(false) : i < wizardStep ? Pal.B("accent") : Pal.B("track") });
            col.Children.Add(dots);
            col.Children.Add(WizardBody());
            return col;
        }

        void WizardGo(int step)
        {
            wizardStep = Math.Max(0, Math.Min(WizardSteps.Length - 1, step));
            if (app.Ready) app.Call("playSound", "page");
            DrawOverlay();
        }

        UIElement WizardBody()
        {
            var col = new StackPanel();
            string id = WizardSteps[wizardStep];
            Action<string, string, string> head = (glyph, title, sub) =>
            {
                var icon = new Border { Width = 76, Height = 76, CornerRadius = new CornerRadius(38), Background = Pal.Ring(false), HorizontalAlignment = HorizontalAlignment.Center, Margin = new Thickness(0, 0, 0, 14) };
                var g = Ui.Icon(glyph, 36, "onAccent"); g.Foreground = Brushes.White;
                icon.Child = g;
                col.Children.Add(icon);
                var t = Ui.Text(title, 26, "text", FontWeights.Black, true); t.TextAlignment = TextAlignment.Center;
                col.Children.Add(t);
                var s = Ui.Text(sub, 14, "muted"); s.TextAlignment = TextAlignment.Center; s.Margin = new Thickness(0, 6, 0, 16);
                col.Children.Add(s);
            };
            Func<bool, string, string, UIElement> status = (ok, text, missingText) =>
            {
                var b = new Border { CornerRadius = new CornerRadius(14), Background = Pal.B(ok ? "okBg" : "idleBg"), Padding = new Thickness(16, 12, 16, 12), Margin = new Thickness(0, 0, 0, 14) };
                var r = new DockPanel();
                var mark = Ui.Icon(ok ? "" : "", 22, ok ? "okFg" : "idleFg");
                mark.Margin = new Thickness(0, 0, 12, 0);
                DockPanel.SetDock(mark, System.Windows.Controls.Dock.Left);
                r.Children.Add(mark);
                r.Children.Add(Ui.Text(ok ? text : missingText, 14, ok ? "okFg" : "idleFg", FontWeights.SemiBold));
                b.Child = r;
                return b;
            };
            switch (id)
            {
                case "welcome":
                    head("", tr("Welcome to 3Dii U Builder!"), tr("It turns your own 3DS games into Wii U games. First it needs a few files from your own consoles: this takes about five minutes, once."));
                    break;
                case "keys":
                    head("", tr("3DS keys"), tr("boot9.bin from your own 3DS opens encrypted game dumps. Decrypted dumps don't need it, so you can skip this step."));
                    col.Children.Add(status(app.B("keysOk"), tr("Found") + ": " + app.S("keysText"), tr("Not found yet")));
                    col.Children.Add(Center(P(tr("What is this?"), "ghost", () => app.Call("explain", "keys"), true, false), P(tr("Choose folder"), "primary", () => app.Call("chooseKeys"), true, false)));
                    break;
                case "otp":
                    head("", "Wii U otp.bin", tr("A small file from your own Wii U: the game is packed with a key from it so your console installs it."));
                    col.Children.Add(status(app.B("otpOk"), tr("Found") + ": " + app.S("otpText"), tr("Not found yet")));
                    col.Children.Add(Center(P(tr("What is this?"), "ghost", () => app.Call("explain", "otp"), true, false), P(tr("Choose file"), "primary", () => app.Call("chooseOtp"), true, false)));
                    break;
                case "system":
                    head("", tr("3DS system files"), tr("The 3DS font and the parts Miis are drawn from. Games need them, and a game dump doesn't have them."));
                    col.Children.Add(status(app.B("sysOk"), tr("Found") + ": " + tr(app.S("sysText")), tr("Not found yet")));
                    col.Children.Add(Center(P(tr("What is this?"), "ghost", () => app.Call("explain", "system"), true, false), P(tr("Choose folder"), "primary", () => app.Call("chooseSystem"), true, false)));
                    break;
                case "dest":
                    head("", tr("Where should your games go?"), tr("Straight onto your Wii U's SD card, or a folder on this PC. You can change it for each game later."));
                    var target = app.S("target");
                    foreach (var c in app.L("cards"))
                    {
                        var path = Conv.F(c, "path");
                        col.Children.Add(Choice(tr("SD card") + "  " + Conv.F(c, "label"), null, target == "card" && Conv.FB(c, "chosen"), () => app.Call("pickCard", path), null));
                    }
                    col.Children.Add(Choice(tr("A folder on this PC"), target == "folder" ? app.S("destText") : null, target == "folder", () => app.Call("setTarget", "folder"),
                                            P(tr("Choose folder"), "secondary", () => app.Call("chooseFolder"))));
                    var again = P(tr("Look again for SD cards"), "ghost", () => app.Call("refreshCards"), true, true);
                    again.HorizontalAlignment = HorizontalAlignment.Center; again.Margin = new Thickness(0, 10, 0, 0);
                    col.Children.Add(again);
                    break;
                default:
                    bool all = !MissingFiles();
                    head(all ? "" : "", all ? tr("You're ready!") : tr("Almost there"),
                         all ? tr("Everything a build needs is here. Add your first game and press Build It!") : tr("Some files are still missing. You can add them later under Settings, Your files."));
                    col.Children.Add(status(app.B("otpOk"), "Wii U otp.bin", "Wii U otp.bin"));
                    col.Children.Add(status(app.B("sysOk"), tr("3DS system files"), tr("3DS system files")));
                    col.Children.Add(status(app.B("keysOk") || !app.B("keysNeeded"), tr("3DS keys"), tr("3DS keys")));
                    break;
            }
            var nav = new DockPanel { Margin = new Thickness(0, 20, 0, 0), LastChildFill = false };
            if (wizardStep > 0) nav.Children.Add(P(tr("Back"), "secondary", () => WizardGo(wizardStep - 1), true, false));
            else nav.Children.Add(P(tr("Skip"), "ghost", EndWizard, true, false));
            Button next;
            if (id == "done") next = P(all_ready() ? tr("Add your first game") : tr("Close"), "primary", () =>
            {
                EndWizard();
                if (all_ready()) app.CallThen("chooseGame", r => { if (app.B("hasGame")) Go("game"); });
            }, true, false);
            else next = P(id == "welcome" ? tr("Let's go") : tr("Next"), "primary", () => WizardGo(wizardStep + 1), true, false);
            DockPanel.SetDock(next, System.Windows.Controls.Dock.Right);
            nav.Children.Add(next);
            col.Children.Add(nav);
            return col;
        }

        bool all_ready() { return !MissingFiles(); }

        static StackPanel Center(params UIElement[] items)
        {
            var p = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Center };
            foreach (var i in items) { var fe = i as FrameworkElement; if (fe != null) fe.Margin = new Thickness(4, 0, 4, 0); p.Children.Add(i); }
            return p;
        }

        // ================================================================ how did it play?
        void OpenPlayReport(int index, string name)
        {
            string result = null, notes = "", on = "wiiu";
            Func<UIElement> card = null;
            card = () =>
            {
                var col = new StackPanel { Width = 600 };
                var t = Ui.Text(tr("How did it play?"), 26, "text", FontWeights.Black, true); t.TextAlignment = TextAlignment.Center;
                col.Children.Add(t);
                var n = Ui.Text(name, 15, "accentText", FontWeights.SemiBold); n.TextAlignment = TextAlignment.Center; n.Margin = new Thickness(0, 4, 0, 18);
                col.Children.Add(n);
                var choices = new UniformGrid { Columns = 3, Margin = new Thickness(0, 0, 0, 16) };
                foreach (var c in new[] { new[] { "great", "", tr("Plays great"), "okBg", "okFg" }, new[] { "issues", "", tr("Plays, with issues"), "warnBg", "warnFg" },
                                          new[] { "broken", "", tr("Doesn't work"), "dangerBg", "dangerFg" } })
                {
                    var key = c[0];
                    bool chosen = result == key;
                    var tile = new Border { Margin = new Thickness(6), Padding = new Thickness(10, 16, 10, 14), CornerRadius = new CornerRadius(18), Cursor = Cursors.Hand,
                                            Background = Pal.B(c[3]), BorderBrush = chosen ? (Brush)Pal.Ring(true) : Brushes.Transparent, BorderThickness = new Thickness(3) };
                    var tc = new StackPanel();
                    var ic = Ui.Icon(c[1], 34, c[4]); ic.Margin = new Thickness(0, 0, 0, 8);
                    tc.Children.Add(ic);
                    var tl = Ui.Text(c[2], 14, c[4], FontWeights.Bold); tl.TextAlignment = TextAlignment.Center;
                    tc.Children.Add(tl);
                    tile.Child = tc;
                    tile.MouseLeftButtonUp += (s, e) => { result = key; Ui.Sound("select"); ShowOverlayKeep(card); };
                    choices.Children.Add(tile);
                }
                col.Children.Add(choices);
                // where it was played: the compatibility list keeps the Wii U's and Cemu's results apart
                var where = new WrapPanel { Margin = new Thickness(0, 0, 0, 14) };
                var wl = Ui.Text(tr("Played on"), 13, "muted", FontWeights.SemiBold); wl.VerticalAlignment = VerticalAlignment.Center; wl.Margin = new Thickness(0, 0, 10, 0);
                where.Children.Add(wl);
                foreach (var w in new[] { new[] { "wiiu", "Wii U" }, new[] { "cemu", "Cemu" } })
                {
                    var key = w[0];
                    var chip = P(w[1], "chip", () => { on = key; Ui.Sound("select"); ShowOverlayKeep(card); }, true, true, on == key);
                    chip.Margin = new Thickness(0, 0, 6, 0);
                    where.Children.Add(chip);
                }
                col.Children.Add(where);
                col.Children.Add(Ui.Text(tr("Anything worth knowing? Frame rate, a scene that broke, Wii U or Cemu."), 13, "muted"));
                var box = new TextBox { Text = notes, AcceptsReturn = true, TextWrapping = TextWrapping.Wrap, Height = 90, Margin = new Thickness(0, 6, 0, 8), Padding = new Thickness(8),
                                        FontSize = 13, Background = Pal.B("panel2"), Foreground = Pal.B("text"), BorderBrush = Pal.B("line"), VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
                box.TextChanged += (s, e) => notes = box.Text;
                col.Children.Add(box);
                col.Children.Add(Ui.Text(tr("This opens a filled-in report on GitHub. You check it there and send it yourself."), 12, "muted"));
                col.Children.Add(Ui.Text(tr("Once the team approves it, the compatibility list in every Builder is updated."), 12, "muted"));
                var nav = new DockPanel { Margin = new Thickness(0, 18, 0, 0), LastChildFill = false };
                nav.Children.Add(P(tr("Cancel"), "secondary", CloseOverlay, true, false));
                var send = P(tr("Open on GitHub"), "primary", () => { app.Call("reportPlay", index, result, notes, on); CloseOverlay(); }, result != null, false);
                DockPanel.SetDock(send, System.Windows.Controls.Dock.Right);
                nav.Children.Add(send);
                col.Children.Add(nav);
                return col;
            };
            ShowOverlay(card);
        }

        // ================================================================ a build's end, while the window isn't in front
        // A card of its own at the bottom right of the screen (service.py sends "buildEnded" in place of a tray message): what happened,
        // and what to do next, one click away. It takes no focus and closes itself after 15 s.
        Window toast;

        void BuildEnded(bool always = false)
        {
            if (!always && IsActive && WindowState != WindowState.Minimized) return;  // the Builds page already shows it
            var last = app.L("history").FirstOrDefault();
            if (last == null) return;
            bool ok = Conv.FB(last, "ok");
            string name = Conv.F(last, "name");
            if (toast != null) toast.Close();
            var w = new Window { WindowStyle = WindowStyle.None, AllowsTransparency = true, Background = Brushes.Transparent, Topmost = true,
                                 ShowInTaskbar = false, ShowActivated = false, SizeToContent = SizeToContent.WidthAndHeight, ResizeMode = ResizeMode.NoResize,
                                 FontFamily = Pal.Font, Title = "3Dii U Builder" };
            var card = new Border { Width = 380, Margin = new Thickness(16), CornerRadius = new CornerRadius(20), Padding = new Thickness(18, 16, 18, 14),
                                    Background = Pal.Dark ? Pal.B("bg") : Brushes.White, BorderBrush = Pal.B("line"), BorderThickness = new Thickness(1),
                                    Effect = new System.Windows.Media.Effects.DropShadowEffect { BlurRadius = 18, ShadowDepth = 4, Opacity = 0.3, Direction = 270 } };
            var col = new StackPanel();
            var head = new DockPanel();
            var close = Ui.Icon("", 12, "muted"); close.Cursor = Cursors.Hand; close.VerticalAlignment = VerticalAlignment.Top;
            close.MouseLeftButtonUp += (o, e) => w.Close();
            DockPanel.SetDock(close, System.Windows.Controls.Dock.Right);
            head.Children.Add(close);
            var badge = new Border { Width = 40, Height = 40, CornerRadius = new CornerRadius(20), Margin = new Thickness(0, 0, 12, 0),
                                     Background = ok ? (Brush)Pal.Ring(false) : Pal.B("dangerBg") };
            var g = Ui.Icon(ok ? "" : "", 20, ok ? "onAccent" : "dangerFg"); if (ok) g.Foreground = Brushes.White;
            badge.Child = g;
            DockPanel.SetDock(badge, System.Windows.Controls.Dock.Left);
            head.Children.Add(badge);
            var words = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
            words.Children.Add(Ui.Text(ok ? tr("Ready to install!") : tr("The build stopped"), 16, "text", FontWeights.Bold, true));
            words.Children.Add(Ui.Text(name, 13, "muted", null, false, false));
            head.Children.Add(words);
            col.Children.Add(head);
            var buttons = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 12, 0, 0) };
            Action show = () => { if (WindowState == WindowState.Minimized) WindowState = WindowState.Normal; Activate(); };
            Action<Button> add = b => { b.Margin = new Thickness(6, 0, 0, 0); buttons.Children.Add(b); };
            if (ok)
            {
                add(P(tr("How did it play?"), "secondary", () => { w.Close(); show(); OpenPlayReport(0, name); }));
                add(P(tr("Open folder"), "primary", () => { w.Close(); app.Call("openHistoryFolder", 0); }));
            }
            else add(P(tr("Show details"), "primary", () => { w.Close(); show(); showLog = true; Go("builds"); }));
            col.Children.Add(buttons);
            card.Child = col;
            w.Content = card;
            var area = SystemParameters.WorkArea;
            w.Loaded += (o, e) =>
            {
                w.Left = area.Right - w.ActualWidth - 8;
                var top = area.Bottom - w.ActualHeight - 8;
                if (Ui.Motion) w.BeginAnimation(Window.TopProperty, new DoubleAnimation(area.Bottom, top, TimeSpan.FromMilliseconds(320))
                                                { EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut } });
                else w.Top = top;
            };
            var timer = new System.Windows.Threading.DispatcherTimer { Interval = TimeSpan.FromSeconds(15) };
            timer.Tick += (o, e) => { timer.Stop(); w.Close(); };
            w.Closed += (o, e) => { timer.Stop(); if (toast == w) toast = null; };
            toast = w;
            w.Show();
            timer.Start();
            app.Call("playSound", ok ? "done" : "error");
        }

        // the same card drawn again (a choice made), without popping in anew
        void ShowOverlayKeep(Func<UIElement> card)
        {
            overlay = card;
            DrawOverlay();
        }
    }
}

// The pages, as Main.qml has them: your games, the open game (extras, saves, look and sound, where it goes, advanced, and the build), builds,
// the compatibility list, settings and help.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Shapes;

namespace BuilderWindow
{
    public partial class MainWindow
    {
        string gameTab = "extras", gamesQuery = "", compatQuery = "", compatFilter = "all", helpQuery = "";
        int openFaq = -1;
        bool showLog;
        string saveOffset = "", saveValueText = "", findText = "";
        int saveBits = 1;

        static void Refresh(ContentControl section) { var a = section.Tag as Action; if (a != null) a(); }

        ContentControl Live(Func<UIElement> build, params string[] names)
        {
            var c = Section(build, names);
            c.Tag = new Action(() => { try { c.Content = build(); } catch (Exception e) { Program.Log("drawing failed: " + e); } });
            return c;
        }

        static StackPanel Line(params UIElement[] items)
        {
            var p = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 4, 0, 4) };
            foreach (var i in items) if (i != null) { var fe = i as FrameworkElement; if (fe != null && fe.Margin == new Thickness(0)) fe.Margin = new Thickness(0, 0, 8, 0); p.Children.Add(i); }
            return p;
        }

        static WrapPanel Flow(params UIElement[] items)
        {
            var p = new WrapPanel { Margin = new Thickness(0, 4, 0, 4) };
            foreach (var i in items) if (i != null) { var fe = i as FrameworkElement; if (fe != null && fe.Margin == new Thickness(0)) fe.Margin = new Thickness(0, 0, 8, 8); p.Children.Add(i); }
            return p;
        }

        TextBlock Note(string text) { var t = Ui.Text(text, 12, "muted"); t.Margin = new Thickness(0, 10, 0, 0); return t; }

        Button P(string text, string tone, Action click, bool enabled = true, bool compact = true, bool selected = false, string tip = null)
        {
            var b = Ui.Pill(text, tone, click, compact, selected);
            b.IsEnabled = enabled;
            if (!string.IsNullOrEmpty(tip)) b.ToolTip = tip;
            return b;
        }

        Button Visible(Button b, bool on) { b.Visibility = Ui.Vis(on); return b; }

        // ---- a newer release, from its offer to its being ready
        UIElement UpdateCard()
        {
            var st = app.S("updateState");
            if (!new[] { "available", "downloading", "unpacking", "ready", "restarting", "failed" }.Contains(st)) return new Grid();
            var holder = new StackPanel();
            var c = Ui.Panel(holder, st == "failed" ? tr("The update stopped") : tr("An update is out") + (app.S("updateTitle").Length > 0 ? ": " + app.S("updateTitle") : ""), null);
            var text = st == "available" ? app.S("updateNotes") : st == "downloading" ? tr("Downloading...") + " " + app.D("updateProgress") + "%"
                     : st == "unpacking" ? tr("Unpacking...") : st == "ready" ? tr("Ready. It opens the next time you start the Builder.") : app.S("updateMessage");
            if (text.Length > 0)
            {
                var t = Ui.Text(text, 13, "muted");
                if (st == "available") { t.MaxHeight = 60; t.TextTrimming = TextTrimming.CharacterEllipsis; }
                c.Children.Add(t);
            }
            if (st == "downloading" || st == "unpacking") { var bar = Ui.Bar(app.D("updateProgress") / 100); bar.Margin = new Thickness(0, 8, 0, 8); c.Children.Add(bar); }
            if (st != "unpacking" && st != "restarting")
                c.Children.Add(Line(
                    Visible(P(tr("Update"), "primary", () => app.Call("startUpdate"), true, false), st == "available"),
                    Visible(P(tr("Restart now"), "primary", () => app.Call("restartForUpdate"), !app.B("building"), false), st == "ready"),
                    Visible(P(tr("Try again"), "primary", () => app.Call("startUpdate"), true, false), st == "failed"),
                    Visible(P(tr("Cancel"), "danger", () => app.Call("cancelUpdate"), true, false), st == "downloading"),
                    Visible(P(tr("Later"), "secondary", () => app.Call("laterUpdate"), true, false), st != "downloading")));
            return holder;
        }

        static readonly string[] UpdateNames = { "updateState", "updateTitle", "updateNotes", "updateProgress", "updateMessage", "building" };

        void OpenGame(string path) { if (!IsBusy()) { Go("game"); app.Call("openRecent", path); } }

        // ================================================================ your games
        void GamesPage(StackPanel col)
        {
            col.Children.Add(Section(UpdateCard, UpdateNames));
            var head = new DockPanel { Margin = new Thickness(0, 0, 0, 18) };
            ContentControl list = null;
            var search = Ui.Field(gamesQuery, tr("Search games"), 190, q => { gamesQuery = q; if (list != null) Refresh(list); });
            search.Height = 44;
            var actions = Section(() => Flow(
                P(tr("Scan a folder"), "secondary", () => app.Call("scanFolder"), !IsBusy(), false),
                P(tr("Scan emulator games"), "secondary", () => app.Call("scanEmulatorGames"), !IsBusy(), false),
                P(tr("Find Wii U"), "secondary", () => app.Call("findWiiu"), !IsBusy(), false),
                P(tr("Update all from SD or FTP"), "secondary", () => app.Call("massUpdateGames"), !IsBusy() && !app.B("bulkScanning"), false),
                P("+ " + tr("Add game"), "primary", () => app.CallThen("chooseGame", r => { if (app.B("hasGame")) Go("game"); }), !IsBusy(), false),
                P("▦", "chip", () => app.Call("setLibraryList", false), true, false, !app.B("libraryList")),
                P("☰", "chip", () => app.Call("setLibraryList", true), true, false, app.B("libraryList"))), With(Busy, "libraryList"));
            var right = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Bottom };
            search.Margin = new Thickness(0, 0, 8, 0);
            right.Children.Add(search);
            right.Children.Add(actions);
            DockPanel.SetDock(right, System.Windows.Controls.Dock.Right);
            head.Children.Add(right);
            var sub = Ui.Text(tr("Drop a .3ds, .cci, .cia or .cxi anywhere on this window to add it. Encrypted or decrypted."), 14, "muted");
            sub.VerticalAlignment = VerticalAlignment.Center; sub.Margin = new Thickness(0, 0, 16, 0);
            head.Children.Add(sub);
            col.Children.Add(head);
            ContentControl tools = null;
            tools = Live(() => LibraryTools(() => { Refresh(tools); Refresh(list); }), With(Busy, "library"));
            libraryRedraw = () => { Refresh(tools); Refresh(list); };
            col.Children.Add(tools);
            list = Live(LibraryView, With(Busy, "library", "libraryList", "otpOk", "sysOk", "keysOk", "keysNeeded"));
            col.Children.Add(list);
        }

        // ---- the library's filter and order (kept in window-cs.json), and the button that builds every outdated game again
        static int StatusRank(string st) { return st == "Complete" ? 0 : st == "Plays" ? 1 : st == "Limited" ? 2 : 3; }

        bool Shown(object g)
        {
            switch (prefs.LibraryFilter)
            {
                case "plays": var st = Conv.F(g, "status"); return st == "Plays" || st == "Complete";
                case "built": return Conv.FB(g, "built");
                case "notbuilt": return !Conv.FB(g, "built");
                case "outdated": return Conv.FB(g, "stale");
                case "favorites": return IsFavorite(Conv.F(g, "path"));
                default: return true;
            }
        }

        // ---- favourites: starred games, first in every order (kept in window-cs.json by path)
        Action libraryRedraw;

        bool IsFavorite(string path) { return prefs.Favorites.Contains(path); }

        void ToggleFavorite(string path)
        {
            Ui.Sound("select");
            if (!prefs.Favorites.Remove(path)) prefs.Favorites.Add(path);
            prefs.Save();
            if (libraryRedraw != null) libraryRedraw();
        }

        UIElement Star(string path, double size)
        {
            bool on = IsFavorite(path);
            var b = new Border { Width = size, Height = size, CornerRadius = new CornerRadius(size / 2), Cursor = Cursors.Hand,
                                 Background = new SolidColorBrush(Color.FromArgb(on ? (byte)235 : (byte)150, 255, 255, 255)),
                                 ToolTip = on ? tr("Remove from favourites") : tr("Add to favourites") };
            b.SetValue(AutomationProperties.NameProperty, on ? tr("Remove from favourites") : tr("Add to favourites"));
            var g = Ui.Icon(on ? "" : "", size * 0.55, "muted");
            if (on) g.Foreground = new SolidColorBrush(Color.FromRgb(0xF2, 0xB7, 0x05));
            b.Child = g;
            b.MouseLeftButtonUp += (o, e) => { ToggleFavorite(path); e.Handled = true; };
            return b;
        }

        List<object> Ordered(IEnumerable<object> games)
        {
            return OrderedBySort(games).OrderBy(g => IsFavorite(Conv.F(g, "path")) ? 0 : 1).ToList();  // OrderBy keeps the sort within each part
        }

        List<object> OrderedBySort(IEnumerable<object> games)
        {
            switch (prefs.LibrarySort)
            {
                case "name": return games.OrderBy(g => Conv.F(g, "name"), StringComparer.CurrentCultureIgnoreCase).ToList();
                case "status": return games.OrderBy(g => StatusRank(Conv.F(g, "status"))).ThenBy(g => Conv.F(g, "name"), StringComparer.CurrentCultureIgnoreCase).ToList();
                case "built": return games.OrderByDescending(g => Conv.F(g, "lastWhen")).ToList();  // "yyyy-mm-dd hh:mm" sorts as text; never built last
                default: return games.Reverse().ToList();  // the library keeps the newest last
            }
        }

        UIElement LibraryTools(Action redo)
        {
            var row = new DockPanel { Margin = new Thickness(0, 0, 0, 16), LastChildFill = false };
            var all = app.L("library");
            int stale = all.Count(g => Conv.FB(g, "stale"));
            var chips = new WrapPanel { VerticalAlignment = VerticalAlignment.Center };
            foreach (var f in new[] { new[] { "all", tr("All") }, new[] { "favorites", "★ " + tr("Favourites") }, new[] { "plays", tr("Playable") }, new[] { "built", tr("Built") }, new[] { "notbuilt", tr("Not built") },
                                      new[] { "outdated", tr("Outdated") } })
            {
                var id = f[0];
                int n = all.Count(g => { var keep = prefs.LibraryFilter; prefs.LibraryFilter = id; var r = Shown(g); prefs.LibraryFilter = keep; return r; });
                var b = P(f[1] + "  " + n, "chip", () => { prefs.LibraryFilter = id; prefs.Save(); redo(); }, true, true, prefs.LibraryFilter == id);
                b.Margin = new Thickness(0, 0, 6, 6);
                chips.Children.Add(b);
            }
            DockPanel.SetDock(chips, System.Windows.Controls.Dock.Left);
            row.Children.Add(chips);
            if (stale > 0)
            {
                var rebuild = P(tr("Rebuild outdated") + " (" + stale + ")", "primary", () =>
                    app.CallThen("queueOutdated", r => { if (Conv.Num(r) > 0) Go("builds"); }), !IsBusy() && !MissingFiles());
                var label2 = new StackPanel { Orientation = Orientation.Horizontal };  // a refresh icon beside the words
                var spin = Ui.Icon("", 15, "onAccent"); spin.Foreground = Brushes.White; spin.Margin = new Thickness(0, 1, 8, 0);
                label2.Children.Add(spin);
                label2.Children.Add(new TextBlock { Text = tr("Rebuild outdated") + " (" + stale + ")", VerticalAlignment = VerticalAlignment.Center });
                rebuild.Content = label2;
                rebuild.ToolTip = tr("Builds every game made with an older Builder again, with its own options, one after the other");
                rebuild.Margin = new Thickness(10, 0, 0, 6);
                DockPanel.SetDock(rebuild, System.Windows.Controls.Dock.Right);
                row.Children.Add(rebuild);
            }
            var sorts = new[] { "added", "name", "status", "built" };
            var sort = Ui.Combo(new[] { tr("Recently added"), tr("Name"), tr("Wii U status"), tr("Last built") }, Math.Max(0, Array.IndexOf(sorts, prefs.LibrarySort)),
                                i => { prefs.LibrarySort = sorts[i]; prefs.Save(); redo(); }, 170);
            sort.Margin = new Thickness(10, 0, 0, 6);
            DockPanel.SetDock(sort, System.Windows.Controls.Dock.Right);
            row.Children.Add(sort);
            var label = Ui.Text(tr("Sort"), 13, "muted", null, false, false);
            label.VerticalAlignment = VerticalAlignment.Center; label.Margin = new Thickness(10, 0, 0, 6);
            DockPanel.SetDock(label, System.Windows.Controls.Dock.Right);
            row.Children.Add(label);
            return row;
        }

        UIElement LibraryView()
        {
            var games = Ordered(app.L("library").Where(g => Shown(g) && (gamesQuery.Length == 0 || Conv.F(g, "name").ToLower().Contains(gamesQuery.ToLower()))));
            bool busy = IsBusy(), missing = MissingFiles();
            if (app.B("libraryList"))
            {
                var rows = new StackPanel();
                foreach (var g in games) rows.Children.Add(LibraryRow(g, busy, missing));
                if (games.Count == 0) rows.Children.Add(Ui.Text(tr("Add a game"), 15, "muted"));
                return rows;
            }
            var wrap = new WrapPanel();
            foreach (var g in games) wrap.Children.Add(LibraryTile(g, busy, missing));
            var add = new Grid { Width = 200, Height = 316, Margin = new Thickness(0, 0, 16, 16), Cursor = Cursors.Hand, Background = Brushes.Transparent };
            add.Children.Add(new Rectangle { RadiusX = 16, RadiusY = 16, Stroke = Pal.B("track"), StrokeThickness = 2, StrokeDashArray = new DoubleCollection { 4, 3 } });
            var ac = new StackPanel { VerticalAlignment = VerticalAlignment.Center, HorizontalAlignment = HorizontalAlignment.Center };
            var plus = Ui.Text("+", 40, "accentText"); plus.HorizontalAlignment = HorizontalAlignment.Center; ac.Children.Add(plus);
            var al = Ui.Text(tr("Add a game"), 14, "text", FontWeights.SemiBold); al.HorizontalAlignment = HorizontalAlignment.Center; ac.Children.Add(al);
            var ad = Ui.Text(tr("or drop its file here"), 12, "muted"); ad.HorizontalAlignment = HorizontalAlignment.Center; ac.Children.Add(ad);
            add.Children.Add(ac);
            add.MouseLeftButtonUp += (s, e) => { if (!busy) app.CallThen("chooseGame", r => { if (app.B("hasGame")) Go("game"); }); };
            wrap.Children.Add(add);
            return wrap;
        }

        string BuiltText(object g)
        {
            var when = Conv.F(g, "lastWhen");
            return when.Length == 0 ? tr("Never built") : (Conv.FB(g, "lastOk") ? tr("Built") : tr("Build failed")) + " " + when;
        }

        UIElement LibraryTile(object g, bool busy, bool missing)
        {
            string name = Conv.F(g, "name"), path = Conv.F(g, "path");
            bool current = Conv.FB(g, "current");
            var tile = new Grid { Width = 200, Height = 366, Margin = new Thickness(0, 0, 16, 16) };
            var glass = Ui.Glass(26, current);
            tile.Children.Add(glass);
            var ring = new Border { CornerRadius = new CornerRadius(26), BorderBrush = Pal.Ring(true), BorderThickness = new Thickness(3), Visibility = Ui.Vis(current), IsHitTestVisible = false };
            tile.Children.Add(ring);
            var col = new StackPanel { Margin = new Thickness(10) };
            var cover = Conv.F(g, "cover");
            var img = Ui.RoundImage(cover.Length > 0 ? cover : Conv.F(g, "icon"), 180, 180, 12, name, 360);
            var pic = new Grid();
            pic.Children.Add(img);
            var star = Star(path, 34);
            ((FrameworkElement)star).HorizontalAlignment = HorizontalAlignment.Left; ((FrameworkElement)star).VerticalAlignment = VerticalAlignment.Top;
            ((FrameworkElement)star).Margin = new Thickness(8);
            pic.Children.Add(star);
            img.Cursor = Cursors.Hand;
            img.ToolTip = tr("Open") + " " + name;
            img.MouseLeftButtonUp += (s, e) => OpenGame(path);
            col.Children.Add(pic);
            var info = new StackPanel { Margin = new Thickness(2, 8, 2, 0) };
            info.Children.Add(Ui.Text(name, 14, "text", FontWeights.SemiBold, false, false));
            var st = Conv.F(g, "status");
            var badges = new WrapPanel { Margin = new Thickness(0, 6, 0, 0) };
            badges.Children.Add(Ui.Badge("Wii U: " + tr(st), Ui.StatusTone(st)));
            info.Children.Add(badges);
            var bt = Ui.Text(BuiltText(g), 12, Conv.F(g, "lastWhen").Length > 0 && !Conv.FB(g, "lastOk") ? "dangerFg" : "muted", null, false, false);
            info.Children.Add(bt);
            if (Conv.FB(g, "stale")) info.Children.Add(Ui.Text(tr("Newer Builder: build again for its fixes"), 12, "accentText", FontWeights.SemiBold));
            var formatKeys = new[] { "wup", "wup-update", "homebrew", "launcher-module", "launcher-both" };
            var formatLabels = new[] { tr("WUP install"), tr("WUP update"), tr("Homebrew"), tr("SD update · Binary"), tr("SD update · Both") };
            var format = Ui.Combo(formatLabels, Math.Max(0, Array.IndexOf(formatKeys, Conv.F(g, "outputFormat"))),
                                  i => app.Call("setGameBuildFormat", path, formatKeys[i]), 178);
            format.IsEnabled = !busy;
            format.ToolTip = tr("Build as") + ": " + name;
            info.Children.Add(format);
            var buttons = new Grid { Margin = new Thickness(0, 8, 0, 0) };
            buttons.ColumnDefinitions.Add(new ColumnDefinition());
            buttons.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(6) });
            buttons.ColumnDefinitions.Add(new ColumnDefinition());
            var opt = P(tr("Options"), "secondary", () => OpenGame(path), !busy);
            opt.MinWidth = 0;
            var build = P(Conv.FB(g, "built") ? tr("Rebuild") : tr("Build"), "primary", () => app.Call("rebuildGame", path), !busy && !missing);
            build.MinWidth = 0;
            Grid.SetColumn(build, 2);
            buttons.Children.Add(opt); buttons.Children.Add(build);
            info.Children.Add(buttons);
            col.Children.Add(info);
            tile.Children.Add(col);
            var remove = P("✕", "danger", () => app.Call("forgetGame", path), !busy);
            remove.MinWidth = 32; remove.Width = 32; remove.Padding = new Thickness(0);
            remove.HorizontalAlignment = HorizontalAlignment.Right; remove.VerticalAlignment = VerticalAlignment.Top; remove.Margin = new Thickness(0, 16, 16, 0);
            remove.Opacity = 0;
            remove.ToolTip = tr("Remove from Your games") + ": " + name;
            tile.Children.Add(remove);
            tile.MouseEnter += (s, e) => { ring.Visibility = Visibility.Visible; glass.Background = Pal.B("glassStrong"); if (!busy) remove.Opacity = 1; };
            tile.MouseLeave += (s, e) => { ring.Visibility = Ui.Vis(current); glass.Background = Pal.B(current ? "glassStrong" : "glass"); remove.Opacity = 0; };
            return tile;
        }

        UIElement LibraryRow(object g, bool busy, bool missing)
        {
            string name = Conv.F(g, "name"), path = Conv.F(g, "path");
            bool current = Conv.FB(g, "current");
            var row = new Grid { Height = 146, Margin = new Thickness(0, 0, 0, 14) };
            var glass = Ui.Glass(26, current);
            row.Children.Add(glass);
            var ring = new Border { CornerRadius = new CornerRadius(26), BorderBrush = Pal.Ring(true), BorderThickness = new Thickness(3), Visibility = Ui.Vis(current), IsHitTestVisible = false };
            row.Children.Add(ring);
            var inner = new DockPanel { Margin = new Thickness(14, 14, 22, 14) };
            var cover = Conv.F(g, "cover");
            var img = Ui.RoundImage(cover.Length > 0 ? cover : Conv.F(g, "icon"), 88, 88, 18, name, 176);
            img.Margin = new Thickness(0, 0, 18, 0);
            DockPanel.SetDock(img, System.Windows.Controls.Dock.Left);
            inner.Children.Add(img);
            var right = new StackPanel { Width = 340, VerticalAlignment = VerticalAlignment.Center };
            DockPanel.SetDock(right, System.Windows.Controls.Dock.Right);
            var tr1 = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
            tr1.Children.Add(Ui.Text(BuiltText(g), 15, Conv.F(g, "lastWhen").Length > 0 && !Conv.FB(g, "lastOk") ? "dangerFg" : "text", FontWeights.Bold, true, false));
            var crown = Ui.Text(Conv.FB(g, "lastOk") ? "♛" : "◇", 20, "muted", null, false, false);
            if (Conv.FB(g, "lastOk")) crown.Foreground = new SolidColorBrush(Color.FromRgb(0xE8, 0xB9, 0x23));
            crown.Margin = new Thickness(8, -4, 0, 0);
            tr1.Children.Add(crown);
            right.Children.Add(tr1);
            var st = Conv.F(g, "status");
            var bar = Ui.Bar(Conv.FB(g, "lastOk") ? 1 : st == "Plays" || st == "Complete" ? 0.66 : 0.12);
            bar.Margin = new Thickness(0, 8, 0, 8);
            right.Children.Add(bar);
            var formatKeys = new[] { "wup", "wup-update", "homebrew", "launcher-module", "launcher-both" };
            var formatLabels = new[] { tr("WUP install"), tr("WUP update"), tr("Homebrew"), tr("SD update · Binary"), tr("SD update · Both") };
            var format = Ui.Combo(formatLabels, Math.Max(0, Array.IndexOf(formatKeys, Conv.F(g, "outputFormat"))),
                                  i => app.Call("setGameBuildFormat", path, formatKeys[i]), 320);
            format.IsEnabled = !busy;
            format.ToolTip = tr("Build as") + ": " + name;
            right.Children.Add(format);
            var btns = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
            var o = P(tr("Options"), "secondary", () => OpenGame(path), !busy); o.Margin = new Thickness(0, 0, 6, 0);
            var b = P(Conv.FB(g, "built") ? tr("Rebuild") : tr("Build"), "primary", () => app.Call("rebuildGame", path), !busy && !missing); b.Margin = new Thickness(0, 0, 6, 0);
            var x = P("✕", "danger", () => app.Call("forgetGame", path), !busy); x.MinWidth = 34; x.ToolTip = tr("Remove from Your games") + ": " + name;
            btns.Children.Add(o); btns.Children.Add(b); btns.Children.Add(x);
            right.Children.Add(btns);
            inner.Children.Add(right);
            var mid = new StackPanel { VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 16, 0) };
            var title = new DockPanel();
            var rowStar = Star(path, 30);
            ((FrameworkElement)rowStar).Margin = new Thickness(0, 0, 10, 0);
            DockPanel.SetDock(rowStar, System.Windows.Controls.Dock.Left);
            title.Children.Add(rowStar);
            title.Children.Add(Ui.Text(name, 24, "text", FontWeights.Black, true, false));
            mid.Children.Add(title);
            var badges = new WrapPanel { Margin = new Thickness(0, 6, 0, 0) };
            badges.Children.Add(Ui.Badge("Wii U: " + tr(st), Ui.StatusTone(st)));
            var cemu = Conv.F(g, "cemu"); if (cemu.Length == 0) cemu = "Untested";
            badges.Children.Add(Ui.Badge("Cemu: " + tr(cemu), Ui.StatusTone(cemu)));
            if (Conv.FB(g, "stale")) badges.Children.Add(Ui.Badge(tr("Newer Builder: build again for its fixes"), "info"));
            mid.Children.Add(badges);
            inner.Children.Add(mid);
            row.Children.Add(inner);
            row.MouseEnter += (s, e) => { ring.Visibility = Visibility.Visible; glass.Background = Pal.B("glassStrong"); };
            row.MouseLeave += (s, e) => { ring.Visibility = Ui.Vis(current); glass.Background = Pal.B(current ? "glassStrong" : "glass"); };
            return row;
        }

        // ================================================================ the open game
        void GamePage(StackPanel col)
        {
            col.Children.Add(Section(() =>
            {
                var holder = new StackPanel();
                if (!app.B("hasGame"))
                {
                    var p = Ui.Panel(holder, tr("No game open"), tr("Pick one of your 3DS games: a .3ds, .cci, .cia or .cxi dump, encrypted or decrypted. Ctrl+O works too."));
                    p.Children.Add(Line(P(tr("Choose a game"), "primary", () => app.Call("chooseGame"), !IsBusy(), false), P(tr("Your games"), "secondary", () => Go("games"), true, false)));
                    return holder;
                }
                var c = Ui.Panel(holder, null, null);
                var row = new DockPanel();
                var tile = app.S("tileUrl");
                var img = Ui.RoundImage(tile.Length > 0 ? tile : app.S("icon"), 132, 132, 14, app.S("gameName"), 264);
                img.VerticalAlignment = VerticalAlignment.Top; img.Margin = new Thickness(0, 0, 20, 0);
                DockPanel.SetDock(img, System.Windows.Controls.Dock.Left);
                row.Children.Add(img);
                var change = P(tr("Change game"), "secondary", () => app.Call("chooseGame"), !IsBusy(), false);
                change.VerticalAlignment = VerticalAlignment.Top;
                DockPanel.SetDock(change, System.Windows.Controls.Dock.Right);
                row.Children.Add(change);
                var info = new StackPanel { Margin = new Thickness(0, 0, 16, 0) };
                info.Children.Add(Ui.Text(app.S("gameName"), 24, "text", FontWeights.SemiBold, true));
                var meta = Ui.Text(app.S("meta") + (app.S("maker").Length > 0 ? "  ·  " + app.S("maker") : ""), 12, "muted", null, false, false);
                meta.FontFamily = Pal.Mono; meta.Margin = new Thickness(0, 6, 0, 6);
                info.Children.Add(meta);
                var badges = new WrapPanel(); badges.Children.Add(Ui.Badge(tr(app.S("badge")), app.B("known") ? "ok" : "idle"));
                info.Children.Add(badges);
                var note = Ui.Text(app.B("building") ? app.S("detail") : app.S("note"), 13, "muted");
                note.MaxHeight = 56;
                info.Children.Add(note);
                row.Children.Add(info);
                c.Children.Add(row);
                return holder;
            }, With(Busy, "hasGame", "tileUrl", "icon", "gameName", "meta", "maker", "badge", "known", "detail", "note")));

            col.Children.Add(Section(() =>
            {
                if (!app.B("hasGame")) return new Grid();
                var g = new Grid();
                g.ColumnDefinitions.Add(new ColumnDefinition());
                g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(18) });
                g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(ActualWidth < 1100 ? 250 : 300) });
                g.Children.Add(GameTabs());
                var build = new StackPanel { VerticalAlignment = VerticalAlignment.Top };
                build.Children.Add(Section(BuildPanel, With(Busy, "hasUpdate", "hasDlc", "hasMod", "hasSave", "artStyle", "destText", "otpOk", "sysOk", "keysOk", "keysNeeded", "strings")));
                Grid.SetColumn(build, 2);
                g.Children.Add(build);
                return g;
            }, "hasGame"));
        }

        UIElement GameTabs()
        {
            var card = new Border { CornerRadius = new CornerRadius(16), Background = Pal.B("panel"), BorderBrush = Pal.B("line"), BorderThickness = new Thickness(1), VerticalAlignment = VerticalAlignment.Top };
            var col = new StackPanel();
            ContentControl body = null;
            ContentControl tabs = null;
            tabs = Live(() =>
            {
                var bar = new Border { Background = Pal.B("panel2"), CornerRadius = new CornerRadius(16, 16, 0, 0), BorderBrush = Pal.B("line"), BorderThickness = new Thickness(0, 0, 0, 1), Padding = new Thickness(8) };
                var w = new WrapPanel();
                foreach (var t in new[] { new[] { "extras", tr("Extras") }, new[] { "saves", tr("Saves") }, new[] { "look", tr("Look and sound") }, new[] { "dest", tr("Destination") }, new[] { "adv", tr("Advanced") } })
                {
                    var id = t[0];
                    var b = P(t[1], "chip", () => { gameTab = id; Refresh(tabs); Refresh(body); Ui.Enter(body.Content as UIElement, 0, 10, 220); }, !IsBusy(), false, gameTab == id);
                    b.Margin = new Thickness(0, 0, 4, 4);
                    w.Children.Add(b);
                }
                bar.Child = w;
                return bar;
            }, Busy);
            col.Children.Add(tabs);
            body = Live(() =>
            {
                var p = new StackPanel { Margin = new Thickness(20, 8, 20, 20), IsEnabled = !IsBusy() };
                switch (gameTab)
                {
                    case "saves": SavesTab(p); break;
                    case "look": LookTab(p); break;
                    case "dest": DestTab(p); break;
                    case "adv": AdvancedTab(p); break;
                    default: ExtrasTab(p); break;
                }
                return p;
            }, With(Busy, "hasUpdate", "updateText", "hasDlc", "dlcText", "hasMod", "modText", "mods",
                    "saveText", "hasSave", "saveEditing", "saveFiles", "saveFile", "saveValue", "saveFound", "saveHex", "savePage", "savePages", "saveBackups",
                    "artStyle", "hasArt", "artUrl", "tileUrl", "icon", "gameName", "coverState", "coverChoices", "artText", "artOwn", "iconText", "hasIconArt",
                    "padArtText", "hasPadArt", "bezelText", "hasBezel", "autoBezel", "bezelUrl", "hasGameSound", "soundSet",
                    "outputFormat", "saveStates", "shaderReport", "wupBaseText", "wupUpdateParts", "wupUpdateVersion", "wupBaseVersion", "homebrewParts", "cards", "target", "wiiuAddress", "wiiuState", "destText",
                    "gameLanguages", "gameLanguage", "gameMenu"));
            col.Children.Add(body);
            card.Child = col;
            return card;
        }

        void ExtrasTab(StackPanel p)
        {
            Ui.Row(p, tr("Update"), app.B("hasUpdate") ? app.S("updateText") : tr("None"), app.B("hasUpdate") ? "ok" : "idle", false,
                P(tr("Choose"), "secondary", () => app.Call("chooseExtra", "update")), Visible(P(tr("Remove"), "danger", () => app.Call("removeExtra", "update")), app.B("hasUpdate")));
            Ui.Row(p, "DLC", app.B("hasDlc") ? app.S("dlcText") : tr("None"), app.B("hasDlc") ? "ok" : "idle", true,
                P(tr("Choose"), "secondary", () => app.Call("chooseExtra", "dlc")), Visible(P(tr("Remove"), "danger", () => app.Call("removeExtra", "dlc")), app.B("hasDlc")));
            var mods = app.L("mods");
            Ui.Row(p, tr("Mods"), mods.Length > 0 ? app.S("modText") : tr("A Luma3DS mod: a .zip or a folder. With a mod, the game counts as untested."), app.B("hasMod") ? "ok" : "idle", true,
                P(".zip", "secondary", () => app.Call("chooseMod", "zip"), tip: tr("Add a mod .zip")), P(tr("Folder"), "secondary", () => app.Call("chooseMod", "folder"), tip: tr("Add a mod folder")));
            // the game's mods, in the order they go on: each on or off, moved, or taken off the list
            for (int i = 0; i < mods.Length; i++)
            {
                int at = i;
                bool on = Conv.Bool(Conv.Field(mods[i], "on"));
                Ui.Row(p, Conv.F(mods[i], "name"), Conv.F(mods[i], "what") + (on ? "" : "  ·  " + tr("off")), null, false,
                    Ui.Toggle(on, _ => app.Call("toggleMod", at), tr("Use this mod")),
                    Visible(P("↑", "secondary", () => app.Call("moveMod", at, -1), tip: tr("Move up")), at > 0),
                    Visible(P("↓", "secondary", () => app.Call("moveMod", at, 1), tip: tr("Move down")), at < mods.Length - 1),
                    P(tr("Remove"), "danger", () => app.Call("removeMod", at)));
            }
            if (mods.Length > 1)
                p.Children.Add(Note(tr("Mods go on from the top down: one lower in the list wins where two change the same file.")));
            p.Children.Add(Note(tr("Drop an update, DLC or mod on the window and it lands here. What you choose is remembered for this game.")));
        }

        void SavesTab(StackPanel p)
        {
            bool editing = app.B("saveEditing"), has = app.B("hasSave");
            Ui.Row(p, tr("3DS save to bring along"), app.S("saveText"), has ? "ok" : "idle", false,
                P(tr("Choose"), "secondary", () => app.Call("bringSave")),
                Visible(P(tr("Edit"), "primary", () => app.Call("editSave")), has && !editing),
                Visible(P(tr("Use original"), "secondary", () => app.Call("useOriginalSave")), editing),
                Visible(P(tr("Remove"), "danger", () => app.Call("removeSave")), has));
            p.Children.Add(Note(editing ? tr("You're editing the Builder's own copy: your backup folder isn't touched. A backup is made before each change.")
                                        : tr("A save folder made by Checkpoint or JKSM on your 3DS, or an emulator's save folder. It goes into the build, and the game starts with it.")));
            if (!editing) return;
            var ed = new StackPanel { Margin = new Thickness(0, 14, 0, 0) };
            ed.Children.Add(Ui.Text(tr("Files in the save"), 14, "text", FontWeights.SemiBold));
            var files = new WrapPanel { Margin = new Thickness(0, 8, 0, 4) };
            foreach (var f in app.L("saveFiles"))
            {
                var name = Conv.F(f, "name");
                double size = Conv.Num(Conv.Field(f, "size"));
                var b = P(name + "  ·  " + (size >= 1024 ? Math.Round(size / 1024) + " KB" : size + " B"), "chip", () => app.Call("selectSaveFile", name), true, true, app.S("saveFile") == name);
                b.Margin = new Thickness(0, 0, 6, 6);
                files.Children.Add(b);
            }
            ed.Children.Add(files);
            ed.Children.Add(Line(P(tr("Replace file"), "secondary", () => app.Call("replaceSaveFile", app.S("saveFile"))),
                                 P(tr("Save file as"), "secondary", () => app.Call("exportSaveFile", app.S("saveFile")))));
            var vt = Ui.Text(tr("A value in the file"), 14, "text", FontWeights.SemiBold); vt.Margin = new Thickness(0, 10, 0, 4);
            ed.Children.Add(vt);
            var offset = Ui.Field(saveOffset, tr("Offset (0x1A0)"), 130, s => saveOffset = s);
            var bits = Ui.Combo(new[] { "8-bit", "16-bit", "32-bit" }, saveBits, i => saveBits = i, 100);
            var value = Ui.Field(app.S("saveValue"), tr("Value"), 130, s => saveValueText = s);
            saveValueText = app.S("saveValue");
            ed.Children.Add(Flow(offset, bits, P(tr("Read"), "secondary", () => app.Call("readSaveValue", saveOffset, new[] { 8, 16, 32 }[Math.Max(0, saveBits)])),
                                 value, P(tr("Write"), "primary", () => app.Call("writeSaveValue", saveOffset, new[] { 8, 16, 32 }[Math.Max(0, saveBits)], saveValueText))));
            var find = Ui.Field(findText, tr("Find text or bytes (1F 00 A2)"), 230, s => findText = s);
            find.KeyDown += (s, e) => { if (e.Key == Key.Enter) app.Call("findInSave", findText); };
            var found = Ui.Text(app.S("saveFound") == "Not found" ? tr("Not found") : app.S("saveFound"), 13, "muted", null, false, false);
            found.VerticalAlignment = VerticalAlignment.Center;
            ed.Children.Add(Flow(find, P(tr("Find next"), "secondary", () => app.Call("findInSave", findText)), found));
            var hex = new Border { CornerRadius = new CornerRadius(10), Background = Pal.B("logBg"), Padding = new Thickness(10), Margin = new Thickness(0, 6, 0, 6) };
            var ht = new TextBlock { Text = app.S("saveHex"), FontFamily = Pal.Mono, FontSize = 12, Foreground = Pal.B("logText") };
            hex.Child = new ScrollViewer { Content = ht, HorizontalScrollBarVisibility = ScrollBarVisibility.Auto, VerticalScrollBarVisibility = ScrollBarVisibility.Disabled };
            ed.Children.Add(hex);
            int pg = (int)app.D("savePage"), pages = (int)app.D("savePages");
            var pl = Ui.Text(tr("Page") + " " + (pg + 1) + " / " + pages, 13, "muted", null, false, false); pl.VerticalAlignment = VerticalAlignment.Center;
            ed.Children.Add(Line(P("◀", "secondary", () => app.Call("saveGoPage", pg - 1), pg > 0), pl, P("▶", "secondary", () => app.Call("saveGoPage", pg + 1), pg + 1 < pages)));
            var bk = Ui.Text(tr("Backups"), 14, "text", FontWeights.SemiBold); bk.Margin = new Thickness(0, 10, 0, 4);
            ed.Children.Add(bk);
            var backups = app.L("saveBackups").Select(Conv.Str).ToList();
            var box = Ui.Combo(backups, backups.Count > 0 ? 0 : -1, i => { }, 230);
            box.IsEnabled = backups.Count > 0;
            ed.Children.Add(Flow(box, P(tr("Restore"), "secondary", () => { if (box.SelectedItem != null) app.Call("restoreSaveBackup", box.SelectedItem as string); }, backups.Count > 0),
                                 P(tr("Export for 3DS"), "secondary", () => app.Call("exportSave"))));
            ed.Children.Add(Note(tr("A 3DS game keeps its numbers little-endian. Change one thing at a time and test it: a wrong value can make the game start a new save.")));
            p.Children.Add(ed);
        }

        void LookTab(StackPanel p)
        {
            var styleRow = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 6, 0, 10) };
            var sl = Ui.Text(tr("Start-up screens"), 14, "text", FontWeights.SemiBold, false, false); sl.VerticalAlignment = VerticalAlignment.Center; sl.Margin = new Thickness(0, 0, 12, 0);
            styleRow.Children.Add(sl);
            var vc = P("Virtual Console", "chip", () => app.Call("setArtStyle", "console"), true, true, app.S("artStyle") == "console"); vc.Margin = new Thickness(0, 0, 6, 0);
            styleRow.Children.Add(vc);
            styleRow.Children.Add(P(tr("Art only"), "chip", () => app.Call("setArtStyle", "picture"), true, true, app.S("artStyle") == "picture"));
            p.Children.Add(styleRow);
            var pics = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 0, 0, 8) };
            var tv = new StackPanel { Margin = new Thickness(0, 0, 14, 0) };
            tv.Children.Add(Ui.RoundImage(app.B("hasArt") ? app.S("artUrl") : "", 192, 108, 10, tr("The game's own icon"), 384));
            tv.Children.Add(Ui.Text(tr("TV start-up"), 12, "muted"));
            pics.Children.Add(tv);
            var ic = new StackPanel();
            var tile = app.S("tileUrl");
            ic.Children.Add(Ui.RoundImage(tile.Length > 0 ? tile : app.S("icon"), 108, 108, 10, app.S("gameName"), 216));
            ic.Children.Add(Ui.Text(tr("Wii U Menu icon"), 12, "muted"));
            pics.Children.Add(ic);
            p.Children.Add(pics);
            var cs = app.S("coverState");
            if (cs.Length > 0)
            {
                var choices = app.L("coverChoices");
                p.Children.Add(Ui.Text(cs == "looking" ? tr("Looking for pictures...") : cs == "badkey" ? tr("SteamGridDB turned the key down. Check it under Settings.")
                                     : cs == "failed" || choices.Length == 0 ? tr("No pictures found. With a SteamGridDB key (Settings) there are more.") : tr("Click one to use it as the start-up art."), 12, "muted"));
                var w = new WrapPanel { Margin = new Thickness(0, 6, 0, 8) };
                foreach (var c in choices)
                {
                    var url = Conv.F(c, "url"); var path = Conv.F(c, "path"); var source = Conv.F(c, "source");
                    var g = new Grid { Width = 176, Height = 112, Margin = new Thickness(0, 0, 8, 8), Cursor = Cursors.Hand, ToolTip = tr("Use this picture") + ": " + source };
                    var im = Ui.RoundImage(url, 170, 106, 8, source, 340);
                    g.Children.Add(im);
                    bool chosen = app.S("artUrl") == url;
                    g.Children.Add(new Border { CornerRadius = new CornerRadius(11), BorderBrush = chosen ? Pal.B("accent") : Pal.B("line"), BorderThickness = new Thickness(chosen ? 3 : 1) });
                    var b = Ui.Badge(source, "info"); b.VerticalAlignment = VerticalAlignment.Bottom; b.Margin = new Thickness(8, 0, 0, 8);
                    g.Children.Add(b);
                    g.MouseLeftButtonUp += (s, e) => { Ui.Sound("select"); app.Call("pickCover", path); };
                    w.Children.Add(g);
                }
                p.Children.Add(w);
            }
            Ui.Row(p, tr("Start-up art"), tr(app.S("artText")), app.B("hasArt") ? "ok" : "idle", true,
                P(tr("More choices"), "secondary", () => app.Call("findCoverChoices"), cs != "looking"), P(tr("Choose"), "secondary", () => app.Call("chooseArt")),
                Visible(P(tr("Default"), "secondary", () => app.Call("findArt")), app.B("artOwn")), Visible(P(tr("Remove"), "danger", () => app.Call("removeArt")), app.B("hasArt")));
            Ui.Row(p, tr("Wii U Menu icon"), tr(app.S("iconText")), app.B("hasIconArt") ? "ok" : "idle", true,
                P(tr("Choose"), "secondary", () => app.Call("chooseIcon")), Visible(P(tr("Remove"), "danger", () => app.Call("removeIcon")), app.B("hasIconArt")));
            Ui.Row(p, tr("GamePad start-up"), tr(app.S("padArtText")), app.B("hasPadArt") ? "ok" : "idle", true,
                P(tr("Choose"), "secondary", () => app.Call("choosePadArt")), Visible(P(tr("Remove"), "danger", () => app.Call("removePadArt")), app.B("hasPadArt")));
            bool bez = app.B("hasBezel"), auto = app.B("autoBezel");
            UIElement bezPic = bez && app.S("bezelUrl").Length > 0 ? Ui.RoundImage(app.S("bezelUrl"), 96, 54, 8, "", 192) : null;
            Ui.Row(p, tr("GamePad bezel"), tr(app.S("bezelText")) + (bez ? "" : auto ? " · " + tr("made from its art when it's built") : " · " + tr("black beside the screens")), bez || auto ? "ok" : "idle", true,
                bezPic, P(tr("From game art"), "secondary", () => app.Call("artBezel"), true, true, false, tr("The game's art beside the GamePad's screens, in place of black")),
                P(tr("Choose"), "secondary", () => app.Call("chooseBezel")), Visible(P(tr("Remove"), "danger", () => app.Call("removeBezel")), bez));
            var snd = Ui.Text(tr("Sound"), 14, "text", FontWeights.SemiBold); snd.Margin = new Thickness(0, 18, 0, 4);
            p.Children.Add(snd);
            bool own = app.B("hasGameSound"), def = app.B("soundSet");
            Ui.Row(p, tr("This game's start-up sound"), own ? tr("Its own sound, for this game only") : def ? tr("Your default sound (Settings)") : tr("None: the game starts silently"), own ? "ok" : "idle", true,
                Visible(P("▶", "secondary", () => app.Call("previewSound", "game")), own),
                P(tr("Game's jingle"), "secondary", () => app.Call("useGameJingle"), true, true, false, tr("The short tune the 3DS plays when the game's banner opens")),
                P(tr("Choose WAV"), "secondary", () => app.Call("chooseGameSound")), Visible(P(tr("Remove"), "danger", () => app.Call("removeGameSound")), own));
            Ui.Row(p, tr("Default start-up sound"), def ? tr("Plays for every game without a sound of its own") : tr("None set"), def ? "ok" : "idle", true,
                Visible(P("▶", "secondary", () => app.Call("previewSound", "default")), def), P(tr("Choose WAV"), "secondary", () => app.Call("chooseSound")),
                Visible(P(tr("Remove"), "danger", () => app.Call("removeSound")), def));
            p.Children.Add(Note(tr("A WAV file becomes the Wii U's .btsnd when you choose it.")));
        }

        void DestTab(StackPanel p)
        {
            var fmt = app.S("outputFormat");
            var keys = new[] { "wup", "wup-update", "homebrew", "launcher-module", "launcher-both" };
            var labels = new[] { tr("WUP install"), tr("WUP update"), tr("Homebrew"), tr("SD update · Binary"),
                                 tr("SD update · Both") };
            Ui.Row(p, tr("Output format"), null, null, false, Ui.Combo(labels, Array.IndexOf(keys, fmt), i => app.Call("setOutputFormat", keys[i])));
            string shaderReport = app.S("shaderReport");
            Ui.Row(p, tr("Wii U shader report"), shaderReport.Length > 0 ? shaderReport : tr("Import a capture from a slow scene"), null, true,
                P(tr("Choose"), "secondary", () => app.Call("chooseShaderReport")),
                Visible(P(tr("Clear"), "ghost", () => app.Call("clearShaderReport")), shaderReport.Length > 0));
            if (fmt == "wup-update" || fmt.StartsWith("launcher-", StringComparison.Ordinal))
                Ui.Row(p, tr("Installed base manifest"), app.S("wupBaseText"), null, true, P(tr("Choose"), "secondary", () => app.Call("chooseWupBase")));
            if (fmt == "wup-update")
            {
                Ui.Row(p, tr("WUP update contents"), null, null, true,
                    Ui.Combo(new[] { tr("Binary only"), tr("WUP update + SD shaders"), tr("Binary + shaders") }, Array.IndexOf(new[] { "binary", "binary-sd", "both" }, app.S("wupUpdateParts")), i => app.Call("setWupUpdateParts", new[] { "binary", "binary-sd", "both" }[i])));
            }
            if (fmt == "wup" || fmt == "wup-update")
            {
                bool upd = fmt == "wup-update";
                var box = Ui.Field(((int)app.D(upd ? "wupUpdateVersion" : "wupBaseVersion")).ToString(), tr(upd ? "Update version" : "Base version"), 110);
                Action commit = () =>
                {
                    int v;
                    if (!int.TryParse(box.Text, out v)) return;
                    v = Math.Max(upd ? 1 : 0, Math.Min(65535, v));
                    app.Call(upd ? "setWupUpdateVersion" : "setWupBaseVersion", v);
                };
                box.LostKeyboardFocus += (s, e) => commit();
                box.KeyDown += (s, e) => { if (e.Key == Key.Enter) commit(); };
                Ui.Row(p, upd ? tr("Update version") : tr("Base version"), null, null, true, box);
            }
            else if (fmt == "homebrew")
            {
                var hk = new[] { "full", "binary", "shaders", "both" };
                Ui.Row(p, tr("Homebrew contents"), null, null, true,
                    Ui.Combo(new[] { tr("Full game"), tr("Binary only"), tr("Shaders only"), tr("Binary + shaders") }, Array.IndexOf(hk, app.S("homebrewParts")), i => app.Call("setHomebrewParts", hk[i])));
            }
            if (!app.B("homeMenu") && (fmt == "wup" || (fmt == "homebrew" && app.S("homebrewParts") == "full")))
                Ui.Row(p, tr("Save states"), tr("Add Save State and Load State to the in-game menu."), null, true,
                    Ui.Toggle(app.B("saveStates"), on => app.Call("setSaveStates", on), tr("Save states")));
            var target = app.S("target");
            foreach (var c in app.L("cards"))
            {
                var path = Conv.F(c, "path");
                bool chosen = target == "card" && Conv.FB(c, "chosen");
                p.Children.Add(Choice(tr("SD card") + "  " + Conv.F(c, "label"), null, chosen, () => app.Call("pickCard", path), Conv.FB(c, "wiiu") ? Ui.Badge(tr("Wii U card"), "info") : null));
            }
            if (app.L("cards").Length == 0) { var t = Ui.Text(tr("No SD card found. Put one in, then look again."), 13, "muted"); t.Margin = new Thickness(0, 8, 0, 0); p.Children.Add(t); }
            p.Children.Add(Choice(tr("Straight to the Wii U, over the network"), app.S("wiiuAddress").Length > 0 ? tr("Wii U at") + " " + app.S("wiiuAddress") + " · ftpiiu" : tr("Set the Wii U's address in Settings"),
                                  target == "wiiu", () => app.Call("setTarget", "wiiu"), P(tr("Find Wii U"), "secondary", () => app.Call("findWiiu"))));
            if (app.S("wiiuState").Length > 0) p.Children.Add(Ui.Text(tr(app.S("wiiuState")), 12, "muted"));
            p.Children.Add(Choice(tr("A folder on this PC"), null, target == "folder", () => app.Call("setTarget", "folder"), P(tr("Choose folder"), "secondary", () => app.Call("chooseFolder"))));
            var dest = new DockPanel { Margin = new Thickness(0, 8, 0, 0) };
            var again = P(tr("Look again"), "secondary", () => app.Call("refreshCards"));
            DockPanel.SetDock(again, System.Windows.Controls.Dock.Right);
            dest.Children.Add(again);
            var dt = Ui.Text(app.S("destText"), 13, "muted", null, false, false); dt.VerticalAlignment = VerticalAlignment.Center;
            dest.Children.Add(dt);
            p.Children.Add(dest);
            p.Children.Add(Note(tr("Afterwards: put the card in your Wii U and install with WUP Installer GX2. If an older build of the game is installed, delete that first.")));
        }

        UIElement Choice(string title, string sub, bool chosen, Action pick, UIElement right)
        {
            var b = new Border { MinHeight = 56, Margin = new Thickness(0, 8, 0, 0), CornerRadius = new CornerRadius(12), Cursor = Cursors.Hand,
                                 Background = Pal.B(chosen ? "navActive" : "panel"), BorderBrush = Pal.B(chosen ? "accent" : "line"), BorderThickness = new Thickness(chosen ? 2 : 1), Padding = new Thickness(16, 8, 12, 8) };
            var d = new DockPanel();
            if (right != null) { DockPanel.SetDock(right, System.Windows.Controls.Dock.Right); var fe = right as FrameworkElement; if (fe != null) fe.VerticalAlignment = VerticalAlignment.Center; d.Children.Add(right); }
            var t = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
            t.Children.Add(Ui.Text(title, 14, "text", FontWeights.SemiBold));
            if (!string.IsNullOrEmpty(sub)) t.Children.Add(Ui.Text(sub, 12, "muted"));
            d.Children.Add(t);
            b.Child = d;
            b.MouseLeftButtonUp += (s, e) => { if (!(e.OriginalSource is DependencyObject) || !IsInsideButton((DependencyObject)e.OriginalSource)) { Ui.Sound("select"); pick(); } };
            return b;
        }

        static bool IsInsideButton(DependencyObject o)
        {
            while (o != null) { if (o is Button) return true; o = o is Visual ? VisualTreeHelper.GetParent(o) : LogicalTreeHelper.GetParent(o); }
            return false;
        }

        void AdvancedTab(StackPanel p)
        {
            var langs = app.L("gameLanguages").Select(Conv.Str).ToList();
            var cur = app.S("gameLanguage");
            Ui.Row(p, tr("Game language"), tr("Used when the game supports it"), null, false,
                Ui.Combo(langs, cur.Length > 0 ? Math.Max(0, langs.IndexOf(cur)) : 0, i => app.Call("setGameLanguage", langs[i])));
            Ui.Row(p, tr("Remembered for this game"), tr("Its update, DLC, mod and language come back when you open it again."), null, true,
                P(tr("Forget"), "secondary", () => app.Call("resetGameOptions")));
            Ui.Row(p, tr("In-game menu"), app.B("gameMenu") ? tr("On, for every game you build. Its shortcut is under Settings.") : tr("Off: left out of the games you build."), null, true,
                P(tr("Settings"), "secondary", () => Go("settings")));
        }

        UIElement BuildPanel()
        {
            var holder = new StackPanel();
            var c = Ui.Panel(holder, tr("This build"), null);
            var rows = new[] {
                new[] { tr("Update"), app.B("hasUpdate") ? tr("Yes") : tr("No") }, new[] { "DLC", app.B("hasDlc") ? tr("Yes") : tr("No") },
                new[] { tr("Mod"), app.B("hasMod") ? tr("Yes") : tr("No") }, new[] { tr("Save"), app.B("hasSave") ? tr("Yes") : tr("No") },
                new[] { tr("Start-up"), app.S("artStyle") == "console" ? "Virtual Console" : tr("Art only") },
                new[] { tr("Goes to"), app.S("destText").Length > 0 ? tr(app.S("destText")) : tr("Not chosen") } };
            foreach (var r in rows)
            {
                var g = new Grid { Margin = new Thickness(0, 3, 0, 3) };
                g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(80) });
                g.ColumnDefinitions.Add(new ColumnDefinition());
                g.Children.Add(Ui.Text(r[0], 13, "muted", null, false, false));
                var v = Ui.Text(r[1], 13, "text", FontWeights.Medium, false, false);
                Grid.SetColumn(v, 1);
                g.Children.Add(v);
                c.Children.Add(g);
            }
            if (MissingFiles())
            {
                var m = new Border { CornerRadius = new CornerRadius(10), Background = Pal.B("dangerBg"), Padding = new Thickness(10, 8, 10, 8), Margin = new Thickness(0, 8, 0, 0), Cursor = Cursors.Hand };
                m.Child = Ui.Text(tr("Some files are missing. Settings shows which."), 12, "dangerFg");
                m.MouseLeftButtonUp += (s, e) => Go("settings");
                c.Children.Add(m);
            }
            c.Children.Add(Note(tr("The first build takes a while: the code is recompiled and the shaders compiled ahead. Building again reuses what's cached.")));
            var build = P(tr("Build It!"), "primary", () => app.Call("build"), !IsBusy(), false);
            build.Height = 48; build.Margin = new Thickness(0, 12, 0, 8); build.HorizontalAlignment = HorizontalAlignment.Stretch;
            c.Children.Add(build);
            var queue = P(tr("Add to queue"), "secondary", () => app.Call("enqueueBuild"), !IsBusy(), false);
            queue.HorizontalAlignment = HorizontalAlignment.Stretch;
            c.Children.Add(queue);
            return holder;
        }

        // ================================================================ builds
        void BuildsPage(StackPanel col)
        {
            ContentControl now = null;
            now = Live(() =>
            {
                var view = app.S("view");
                var holder = new StackPanel();
                if (view == "form" && !app.B("building"))
                {
                    var e = Ui.Panel(holder, tr("No build running"), tr("Open a game and press Build It!, or build one again from Your games."));
                    e.Children.Add(Line(P(tr("Your games"), "secondary", () => Go("games"), true, false)));
                    return holder;
                }
                var c = Ui.Panel(holder, view == "failed" ? tr("The build stopped") : view == "done" ? tr("Ready to install!") : tr("Building now"),
                                 view == "building" ? app.S("buildName") : app.S("resultText"));
                var stages = app.L("stages");
                int stage = (int)app.D("stage");
                if (stages.Length > 0 && view != "done")
                {
                    var g = new Grid { Margin = new Thickness(0, 8, 0, 8) };
                    for (int i = 0; i < stages.Length; i++)
                    {
                        g.ColumnDefinitions.Add(new ColumnDefinition());
                        var s = new StackPanel { Margin = new Thickness(0, 0, 6, 0) };
                        var line = new Border { Height = 6, CornerRadius = new CornerRadius(3),
                                                Background = Pal.B(i < stage ? "accent" : i == stage ? (app.B("failed") ? "red" : "accentText") : "line") };
                        if (i == stage && app.B("building"))
                        {
                            var pulse = new System.Windows.Media.Animation.DoubleAnimation(1, 0.4, TimeSpan.FromMilliseconds(600)) { AutoReverse = true, RepeatBehavior = System.Windows.Media.Animation.RepeatBehavior.Forever };
                            line.BeginAnimation(UIElement.OpacityProperty, pulse);
                        }
                        s.Children.Add(line);
                        var l = Ui.Text(tr(Conv.Str(stages[i])), 12, i <= stage ? "text" : "muted", FontWeights.SemiBold, false, false);
                        l.Margin = new Thickness(0, 6, 0, 0);
                        s.Children.Add(l);
                        Grid.SetColumn(s, i);
                        g.Children.Add(s);
                    }
                    c.Children.Add(g);
                }
                if (view == "building")
                {
                    var pr = new DockPanel { Margin = new Thickness(0, 4, 0, 4) };
                    var pct = Ui.Text(Math.Round(app.D("progress") * 100) + "%", 13, "text", null, false, false); pct.Margin = new Thickness(10, 0, 0, 0);
                    DockPanel.SetDock(pct, System.Windows.Controls.Dock.Right);
                    pr.Children.Add(pct);
                    pr.Children.Add(Ui.Bar(app.D("progress")));
                    c.Children.Add(pr);
                    c.Children.Add(Ui.Text(app.S("detail"), 12, "muted", null, false, false));
                    if (app.B("notify")) c.Children.Add(Note(tr("You get a Windows notification when it ends, also with the window minimised.")));
                }
                var busy = IsBusy();
                var btns = new WrapPanel { Margin = new Thickness(0, 10, 0, 0) };
                Action<Button> add = b => { b.Margin = new Thickness(0, 0, 8, 8); btns.Children.Add(b); };
                if (view != "done") add(P(showLog ? tr("Hide details") : tr("Details"), "secondary", () => { showLog = !showLog; Refresh(now); }, true, false));
                if (view == "building" && !app.B("queueRunning")) add(P(tr("Cancel"), "danger", () => app.Call("cancel"), app.B("building"), false));
                if (view == "done")
                {
                    add(P(tr("Open folder"), "primary", () => app.Call("openFolder"), !busy, false));
                    add(P(tr("Build another"), "secondary", () => { app.Call("back"); Go("games"); }, !busy, false));
                    var last = app.L("history").FirstOrDefault();
                    if (last != null && Conv.FB(last, "ok")) add(P(tr("How did it play?"), "ghost", () => OpenPlayReport(0, Conv.F(last, "name")), true, false));
                }
                if (view == "failed") add(P(tr("Back"), "secondary", () => { app.Call("back"); Go("game"); }, !busy, false));
                c.Children.Add(btns);
                if (showLog && view != "done") c.Children.Add(LogBox());
                return holder;
            }, With(Busy, "view", "buildName", "resultText", "stages", "stage", "failed", "progress", "detail", "notify"));
            col.Children.Add(now);
            col.Children.Add(Section(() =>
            {
                var items = app.L("queueItems");
                var holder = new StackPanel();
                if (items.Length == 0) return holder;
                var c = Ui.Panel(holder, tr("Queue"), tr("Each game builds with the options it had when you added it."));
                for (int i = 0; i < items.Length; i++)
                {
                    var it = items[i]; int index = i;
                    var st = Conv.F(it, "status");
                    Ui.Row(c, Conv.F(it, "name"), tr(st) + (Conv.F(it, "detail").Length > 0 ? " · " + Conv.F(it, "detail") : ""),
                           st == "Done" || st == "Building" ? "ok" : st == "Failed" ? "bad" : "idle", i > 0,
                           Visible(P(tr("Remove"), "danger", () => app.Call("removeQueued", index), !IsBusy()), st == "Queued"));
                }
                bool running = app.B("queueRunning");
                c.Children.Add(Line(P(running ? tr("Stop queue") : tr("Run queue"), running ? "danger" : "primary", () => { if (running) app.Call("cancel"); else app.Call("startQueue"); },
                                      running || (!IsBusy() && app.D("queuePending") > 0), false),
                                    P(tr("Clear queue"), "secondary", () => app.Call("clearQueue"), !IsBusy(), false)));
                return holder;
            }, With(Busy, "queueItems", "queuePending")));
            col.Children.Add(Section(StatsPanel, "history"));
            col.Children.Add(Section(() =>
            {
                var hist = app.L("history");
                var holder = new StackPanel();
                var c = Ui.Panel(holder, tr("History"), hist.Length > 0 ? "" : tr("Builds that finished show up here."));
                bool busy = IsBusy(), missing = MissingFiles();
                for (int i = 0; i < hist.Length; i++)
                {
                    var h = hist[i]; int index = i;
                    bool ok = Conv.FB(h, "ok");
                    var sub = (ok ? tr("Done") : tr("Failed")) + " · " + Conv.F(h, "when") + (Conv.F(h, "duration").Length > 0 ? " · " + Conv.F(h, "duration") : "")
                            + (Conv.F(h, "dest").Length > 0 ? " · " + Conv.F(h, "dest") : "") + (ok ? "" : "\n" + Conv.F(h, "detail"));
                    var path = Conv.F(h, "path");
                    Ui.Row(c, Conv.F(h, "name"), sub, ok ? "ok" : "bad", i > 0,
                           Visible(P(tr("Open folder"), "secondary", () => app.Call("openHistoryFolder", index)), ok),
                           P(tr("Details"), "secondary", () => app.Call("showHistoryDetails", index)),
                           Visible(P(tr("Report a problem"), "ghost", () => app.Call("reportProblem", index)), !ok),
                           Visible(P(tr("How did it play?"), "ghost", () => OpenPlayReport(index, Conv.F(h, "name"))), ok),
                           P(tr("Build again"), "secondary", () => app.Call("rebuildGame", path), !busy && !missing));
                }
                if (hist.Length > 0) c.Children.Add(Line(P(tr("Clear history"), "ghost", () => app.Call("clearHistory"), !busy)));
                return holder;
            }, With(Busy, "history", "otpOk", "sysOk", "keysOk", "keysNeeded")));
        }

        // ---- your statistics, from the builds the Builder remembers (gui.HISTORY_MAX, the last 40)
        static string Duration(double seconds)
        {
            var t = TimeSpan.FromSeconds(seconds);
            return t.TotalHours >= 1 ? string.Format("{0} h {1:00} min", (int)t.TotalHours, t.Minutes) : t.TotalMinutes >= 1 ? string.Format("{0} min", (int)Math.Round(t.TotalMinutes)) : string.Format("{0} s", (int)t.TotalSeconds);
        }

        UIElement StatsPanel()
        {
            var hist = app.L("history");
            var holder = new StackPanel();
            if (hist.Length == 0) return holder;
            int ok = hist.Count(h => Conv.FB(h, "ok"));
            double seconds = hist.Sum(h => Conv.Num(Conv.Field(h, "seconds")));
            var okSeconds = hist.Where(h => Conv.FB(h, "ok") && Conv.Num(Conv.Field(h, "seconds")) > 0).Select(h => Conv.Num(Conv.Field(h, "seconds"))).ToList();
            var games = hist.Select(h => Conv.F(h, "name")).Where(n => n.Length > 0).ToList();
            var most = games.GroupBy(n => n).OrderByDescending(g => g.Count()).FirstOrDefault();
            var c = Ui.Panel(holder, tr("Your statistics"), tr("From your last builds, as the Builder remembers them."));
            var tiles = new UniformGrid { Columns = ActualWidth < 1100 ? 2 : 4, Margin = new Thickness(0, 6, 0, 4) };
            Action<string, string, string> tile = (glyph, value, label) =>
            {
                var b = new Border { CornerRadius = new CornerRadius(18), Background = Pal.B("navActive"), Padding = new Thickness(16, 12, 16, 12), Margin = new Thickness(0, 0, 10, 10) };
                var st = new StackPanel();
                var top = new StackPanel { Orientation = Orientation.Horizontal };
                var ic = Ui.Icon(glyph, 18, "accentText"); ic.Margin = new Thickness(0, 0, 8, 0); top.Children.Add(ic);
                top.Children.Add(Ui.Text(label, 13, "muted", FontWeights.SemiBold, false, false));
                st.Children.Add(top);
                var v = Ui.Text(value, 28, "text", FontWeights.Black, true, false); v.Margin = new Thickness(0, 4, 0, 0);
                st.Children.Add(v);
                b.Child = st;
                tiles.Children.Add(b);
            };
            tile("", hist.Length.ToString(), tr("Builds"));
            tile("", Math.Round(100.0 * ok / hist.Length) + "%", tr("Succeeded"));
            tile("", Duration(seconds), tr("Time building"));
            tile("", games.Distinct().Count().ToString(), tr("Games"));
            c.Children.Add(tiles);
            var lines = new List<string>();
            if (most != null && most.Count() > 1) lines.Add(tr("Built most") + ": " + most.Key + " (" + most.Count() + "x)");
            if (okSeconds.Count > 0) lines.Add(tr("A build takes about") + " " + Duration(okSeconds.Average()) + (hist.Length - ok > 0 ? "  ·  " + (hist.Length - ok) + " " + tr("failed") : ""));
            foreach (var l in lines) c.Children.Add(Ui.Text(l, 13, "muted"));
            return holder;
        }

        UIElement LogBox()
        {
            var b = new Border { CornerRadius = new CornerRadius(18), Background = Pal.B("logBg"), Padding = new Thickness(12), Margin = new Thickness(0, 8, 0, 0), Height = 240 };
            var t = new TextBox { IsReadOnly = true, Background = Brushes.Transparent, BorderThickness = new Thickness(0), Foreground = Pal.B("logText"), FontFamily = Pal.Mono, FontSize = 12,
                                  VerticalScrollBarVisibility = ScrollBarVisibility.Auto, HorizontalScrollBarVisibility = ScrollBarVisibility.Auto, Text = app.S("log") };
            Action follow = () => { t.Text = app.S("log"); t.ScrollToEnd(); };
            On(pageDeps, () => { if (t.IsLoaded) follow(); }, new[] { "log" });
            t.Loaded += (s, e) => t.ScrollToEnd();
            b.Child = t;
            return b;
        }

        // ================================================================ the compatibility list
        void CompatPage(StackPanel col)
        {
            col.Children.Add(Ui.Text(tr("Playtests on a Wii U and in Cemu. Limited checks cover start-up or setup scenes. With a mod, every game counts as untested."), 14, "muted"));
            ContentControl list = null, chips = null;
            var search = Ui.Field(compatQuery, tr("Search"), 220, q => { compatQuery = q; if (list != null) Refresh(list); });
            search.Margin = new Thickness(0, 0, 8, 0);
            chips = Live(() =>
            {
                var w = new StackPanel { Orientation = Orientation.Horizontal };
                foreach (var f in new[] { new[] { "all", tr("All platforms") }, new[] { "wiiu", tr("Plays on Wii U") }, new[] { "cemu", tr("Plays in Cemu") } })
                {
                    var id = f[0];
                    var b = P(f[1], "chip", () => { compatFilter = id; Refresh(chips); Refresh(list); }, true, true, compatFilter == id);
                    b.Margin = new Thickness(0, 0, 8, 0);
                    w.Children.Add(b);
                }
                return w;
            });
            var bar = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 14, 0, 14) };
            bar.Children.Add(search); bar.Children.Add(chips);
            col.Children.Add(bar);
            col.Children.Add(Section(() =>
            {
                var b = new Border { CornerRadius = new CornerRadius(12), Background = Pal.B("panel"), BorderBrush = Pal.B("line"), BorderThickness = new Thickness(1), Padding = new Thickness(14, 6, 8, 6), Margin = new Thickness(0, 0, 0, 18) };
                var d = new DockPanel();
                var st = app.S("compatState"); var when = app.S("compatFetched");
                var check = P(tr("Check now"), "secondary", () => app.Call("refreshCompat"), st != "checking");
                DockPanel.SetDock(check, System.Windows.Controls.Dock.Right);
                d.Children.Add(check);
                var dot = new Ellipse { Width = 8, Height = 8, Margin = new Thickness(0, 0, 10, 0), Fill = Pal.B(st == "failed" ? "red" : when.Length > 0 ? "okDot" : "track"), VerticalAlignment = VerticalAlignment.Center };
                d.Children.Add(dot);
                var t = Ui.Text(st == "checking" ? tr("Looking on GitHub...") : st == "failed" ? tr("GitHub couldn't be reached. This is the list this Builder came with.")
                              : when.Length > 0 ? tr("Updated from GitHub") + " " + when : tr("The list this Builder came with. New playtests come from GitHub without a new app."), 13, "text", null, false, false);
                t.VerticalAlignment = VerticalAlignment.Center;
                d.Children.Add(t);
                b.Child = d;
                return b;
            }, "compatState", "compatFetched"));
            list = Live(() =>
            {
                var holder = new StackPanel();
                var rows = new Grid { Margin = new Thickness(0, 0, 0, 18) };
                rows.Children.Add(Ui.Glass(26, false));
                var inner = new StackPanel();
                int i = 0;
                foreach (var g in app.L("compatList"))
                {
                    string name = Conv.F(g, "name"), ws = Conv.F(g, "wiiu_status"), cs = Conv.F(g, "cemu_status");
                    if (compatQuery.Length > 0 && !name.ToLower().Contains(compatQuery.ToLower())) continue;
                    if (compatFilter == "wiiu" && ws != "Complete" && ws != "Plays") continue;
                    if (compatFilter == "cemu" && cs != "Plays") continue;
                    var r = new Grid();
                    if (i++ > 0) r.Children.Add(new Border { Height = 1, Background = Pal.B("line"), VerticalAlignment = VerticalAlignment.Top });
                    var d = new DockPanel { Margin = new Thickness(20, 12, 20, 12) };
                    var badges = new StackPanel { HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(12, 0, 0, 0) };
                    var b1 = Ui.Badge("Wii U: " + tr(ws), Ui.StatusTone(ws)); b1.HorizontalAlignment = HorizontalAlignment.Right; badges.Children.Add(b1);
                    var b2 = Ui.Badge("Cemu: " + tr(cs), Ui.StatusTone(cs)); b2.HorizontalAlignment = HorizontalAlignment.Right; badges.Children.Add(b2);
                    DockPanel.SetDock(badges, System.Windows.Controls.Dock.Right);
                    d.Children.Add(badges);
                    var t = new StackPanel();
                    t.Children.Add(Ui.Text(name, 14, "text", FontWeights.SemiBold));
                    var wn = Conv.F(g, "wiiu_note"); var cn = Conv.F(g, "cemu_note");
                    if (wn.Length > 0 && compatFilter != "cemu") t.Children.Add(Ui.Text("Wii U · " + wn, 13, "muted"));
                    if (cn.Length > 0 && compatFilter != "wiiu") t.Children.Add(Ui.Text("Cemu · " + cn, 13, "muted"));
                    d.Children.Add(t);
                    r.Children.Add(d);
                    inner.Children.Add(r);
                }
                rows.Children.Add(inner);
                holder.Children.Add(rows);
                return holder;
            }, "compatList");
            col.Children.Add(list);
        }

        // ================================================================ settings
        void SettingsPage(StackPanel col)
        {
            col.Children.Add(Section(UpdateCard, UpdateNames));
            col.Children.Add(Section(() =>
            {
                var holder = new StackPanel();
                var c = Ui.Panel(holder, tr("Your files"), tr("They stay on this PC. The Builder never shows or keeps keys."));
                c.IsEnabled = !IsBusy();
                Ui.Row(c, tr("3DS keys"), tr(app.S("keysText")), app.B("keysOk") ? "ok" : app.B("keysNeeded") ? "bad" : "idle", false,
                    P(tr("What is this?"), "ghost", () => app.Call("explain", "keys")), P(tr("Folder"), "secondary", () => app.Call("chooseKeys")));
                Ui.Row(c, "Wii U otp.bin", tr(app.S("otpText")), app.B("otpOk") ? "ok" : "bad", true,
                    P(tr("What is this?"), "ghost", () => app.Call("explain", "otp")), P(tr("File"), "secondary", () => app.Call("chooseOtp")));
                Ui.Row(c, tr("3DS system files"), tr(app.S("sysText")), app.B("sysOk") ? "ok" : "bad", true,
                    P(tr("What is this?"), "ghost", () => app.Call("explain", "system")), P(tr("Folder"), "secondary", () => app.Call("chooseSystem")));
                c.Children.Add(Line(P(tr("Setup wizard"), "ghost", OpenWizard, true, true)));
                return holder;
            }, With(Busy, "keysText", "keysOk", "keysNeeded", "otpText", "otpOk", "sysText", "sysOk")));
            var grid = new Grid();
            grid.ColumnDefinitions.Add(new ColumnDefinition());
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(18) });
            grid.ColumnDefinitions.Add(new ColumnDefinition());
            var left = new StackPanel(); var right = new StackPanel();
            Grid.SetColumn(right, 2);
            grid.Children.Add(left); grid.Children.Add(right);
            col.Children.Add(grid);

            left.Children.Add(Section(() =>
            {
                var h = new StackPanel();
                var c = Ui.Panel(h, tr("Language"), tr("Follows Windows unless you choose one. Texts without a translation stay English."));
                var w = new WrapPanel();
                var langs = app.L("uiLanguages");
                var sys = langs.FirstOrDefault(l => Conv.F(l, "code") == app.S("systemLanguage"));
                var s = P(tr("System") + " (" + (sys != null ? Conv.F(sys, "name") : "English") + ")", "chip", () => app.Call("setLanguage", "system"), true, true, app.S("uiLanguage") == "system");
                s.Margin = new Thickness(0, 0, 6, 6); w.Children.Add(s);
                foreach (var l in langs)
                {
                    var code = Conv.F(l, "code");
                    var b = P(Conv.F(l, "name"), "chip", () => app.Call("setLanguage", code), true, true, app.S("uiLanguage") == code);
                    b.Margin = new Thickness(0, 0, 6, 6); w.Children.Add(b);
                }
                c.Children.Add(w);
                return h;
            }, "uiLanguage", "uiLanguages", "systemLanguage"));
            right.Children.Add(Section(() =>
            {
                var h = new StackPanel();
                var c = Ui.Panel(h, tr("Sound"), tr("A click for what you press, and calm music behind the window. Both are made by the Builder itself."));
                Ui.Row(c, tr("Clicks and chimes"), null, null, false, Ui.Toggle(app.B("soundFx"), on => app.Call("setSoundFx", on), tr("Clicks and chimes")));
                if (app.B("soundFx")) c.Children.Add(Ui.Slider(app.D("fxVolume"), v => app.Call("setFxVolume", v)));
                Ui.Row(c, tr("Background music"), null, null, true, Ui.Toggle(app.B("soundMusic"), on => app.Call("setSoundMusic", on), tr("Background music")));
                if (app.B("soundMusic")) c.Children.Add(Ui.Slider(app.D("musicVolume"), v => app.Call("setMusicVolume", v)));
                return h;
            }, "soundFx", "fxVolume", "soundMusic", "musicVolume"));
            left.Children.Add(Section(() =>
            {
                var h = new StackPanel();
                var c = Ui.Panel(h, tr("Appearance"), null);
                var w = new WrapPanel();
                foreach (var m in new[] { new[] { "system", tr("System") }, new[] { "light", tr("Light") }, new[] { "dark", tr("Dark") } })
                {
                    var id = m[0];
                    var b = P(m[1], "chip", () => app.Call("setThemeMode", id), true, true, app.S("themeMode") == id);
                    b.Margin = new Thickness(0, 0, 6, 6); w.Children.Add(b);
                }
                c.Children.Add(w);
                // the colour theme (Ui.cs, Pal.Themes): a swatch of its two colours and its name; kept in window-cs.json
                var tl = Ui.Text(tr("Colour theme"), 15, "text", FontWeights.Bold, true); tl.Margin = new Thickness(0, 10, 0, 6);
                c.Children.Add(tl);
                var themes = new WrapPanel();
                foreach (var t in Pal.Themes)
                {
                    var id = t[0];
                    bool chosen = prefs.Theme == id;
                    var chip = new Border { CornerRadius = new CornerRadius(18), Padding = new Thickness(6, 5, 12, 5), Margin = new Thickness(0, 0, 6, 6), Cursor = Cursors.Hand,
                                            Background = Pal.B(chosen ? "glassStrong" : "glass"), BorderBrush = chosen ? (Brush)Pal.Ring(true) : Pal.B("glassLine"),
                                            BorderThickness = new Thickness(chosen ? 3 : 1.5), ToolTip = tr(t[1]) };
                    var r = new StackPanel { Orientation = Orientation.Horizontal };
                    r.Children.Add(new Ellipse { Width = 22, Height = 22, Fill = Pal.Swatch(id), Stroke = Brushes.White, StrokeThickness = 2, Margin = new Thickness(0, 0, 8, 0) });
                    var name = Ui.Text(tr(t[1]), 13, "text", FontWeights.SemiBold, false, false); name.VerticalAlignment = VerticalAlignment.Center;
                    r.Children.Add(name);
                    chip.Child = r;
                    chip.SetValue(AutomationProperties.NameProperty, tr(t[1]));
                    chip.MouseLeftButtonUp += (o, e) =>
                    {
                        Ui.Sound("select");
                        prefs.Theme = id; prefs.Save();
                        Dispatcher.BeginInvoke(new Action(BuildAll));  // every colour of the window, drawn again
                    };
                    themes.Children.Add(chip);
                }
                c.Children.Add(themes);
                Ui.Row(c, tr("Notify me when a build ends"), tr("A Windows notification, when the window isn't in front"), null, true,
                    Ui.Toggle(app.B("notify"), on => app.Call("setNotify", on), tr("Notify me when a build ends")));
                Ui.Row(c, tr("Light effects"), tr("No blur, shadows or drifting colour: easier on a slow or troublesome graphics card"), null, true,
                    Ui.Toggle(app.B("liteGraphics"), on => app.Call("setLite", on), tr("Light effects")));
                Ui.Row(c, tr("Open the log"), tr("Show window.log, to send with a report"), null, true, P(tr("Open the log"), "secondary", () => app.Call("openLog")));
                return h;
            }, "themeMode", "notify", "liteGraphics"));
            right.Children.Add(Section(() =>
            {
                var h = new StackPanel();
                var c = Ui.Panel(h, tr("Art and sound"), null);
                Ui.Row(c, tr("Banners and icons"), app.B("artKeySet") ? tr("From SteamGridDB, with your key. GameTDB's covers fill in where it has nothing.")
                                                                      : tr("Covers from GameTDB. With a free SteamGridDB key (steamgriddb.com, Preferences, API) each game gets a wide banner."), null, false,
                    P(app.B("artKeySet") ? tr("Key") : tr("Add key"), "secondary", () => app.Call("setArtKey")));
                Ui.Row(c, tr("Game art beside the GamePad's screens"), tr("Every game without a bezel of its own gets one made from its art, in place of black"), null, true,
                    Ui.Toggle(app.B("autoBezel"), on => app.Call("setAutoBezel", on), tr("Game art beside the GamePad's screens")));
                bool def = app.B("soundSet");
                Ui.Row(c, tr("Default start-up sound"), def ? tr("Plays while a game starts") : tr("None: games start silently"), def ? "ok" : "idle", true,
                    P(tr("Choose WAV"), "secondary", () => app.Call("chooseSound")), Visible(P(tr("Remove"), "danger", () => app.Call("removeSound")), def));
                return h;
            }, "artKeySet", "autoBezel", "soundSet"));
            left.Children.Add(Section(() =>
            {
                var h = new StackPanel();
                var c = Ui.Panel(h, tr("In-game menu"), null);
                bool on = app.B("gameMenu");
                Ui.Row(c, tr("Overlay on the TV and GamePad"), on ? tr("In the games you build") : tr("Left out of the games you build"), null, false,
                    Ui.Toggle(on, v => app.Call("setGameMenu", v), "In-game menu"));
                if (on)
                {
                    var sc = app.S("menuShortcut");
                    Ui.Row(c, tr("Shortcut"), sc.Length > 0 ? tr("Press both buttons together. Applies to new builds.") : tr("Default: click the left stick."), null, true);
                    var buttons = app.L("menuButtons").Select(Conv.Str).ToList();
                    var parts = sc.Split('+');
                    string first = sc.Length > 0 ? parts[0] : "", second = parts.Length > 1 ? parts[1] : "";
                    var firstItems = new List<string> { "Default" }; firstItems.AddRange(buttons);
                    var one = Ui.Combo(firstItems, first.Length > 0 ? Math.Max(0, firstItems.IndexOf(first)) : 0, i =>
                    {
                        if (i <= 0) { app.Call("setMenuShortcut", ""); return; }
                        var chosen = firstItems[i];
                        var other = second.Length > 0 && second != chosen ? second : first.Length > 0 && first != chosen ? first : chosen == "L Stick" ? "R Stick" : "L Stick";
                        app.Call("setMenuShortcut", chosen + "+" + other);
                    }, 134);
                    one.IsEnabled = !IsBusy();
                    var others = buttons.Where(b => b != first).ToList();
                    var two = Ui.Combo(others, others.IndexOf(second), i => app.Call("setMenuShortcut", first + "+" + others[i]), 134);
                    two.Visibility = Ui.Vis(first.Length > 0);
                    two.IsEnabled = !IsBusy();
                    c.Children.Add(Flow(one, two));
                    var style = app.S("menuStyle");
                    Ui.Row(c, tr("Menu style"), style == "vc" ? tr("Virtual Console: the Wii U's DS Virtual Console menu, from your own copy") : style == "classic" ? tr("Classic") : tr("New"), null, true,
                        P(tr("New"), "chip", () => app.Call("setMenuStyle", "new"), true, true, style == "new"), P(tr("Classic"), "chip", () => app.Call("setMenuStyle", "classic"), true, true, style == "classic"),
                        P(tr("Virtual Console"), "chip", () => app.Call("setMenuStyle", "vc"), true, true, style == "vc"));
                    if (style == "vc")
                    {
                        Ui.Row(c, tr("DS Virtual Console game"), app.S("vcMenuText"), app.B("vcMenuReady") ? "ok" : "bad", true, P(tr("Folder"), "secondary", () => app.Call("chooseVcMenu"), !IsBusy()));
                        var prev = app.S("vcMenuPreview");
                        if (prev.Length > 0)
                        {
                            Ui.Forget(prev);
                            var img = new Image { Source = Ui.Picture(prev, 960), MaxWidth = 480, Stretch = Stretch.Uniform, HorizontalAlignment = HorizontalAlignment.Left, Margin = new Thickness(0, 6, 0, 6) };
                            c.Children.Add(img);
                        }
                    }
                }
                Ui.Row(c, tr("Online Play"), null, null, true, P(tr("Set up SD card"), "secondary", () => app.Call("configureOnline"), !IsBusy()));
                return h;
            }, With(Busy, "gameMenu", "menuShortcut", "menuButtons", "menuStyle", "vcMenuText", "vcMenuReady", "vcMenuPreview")));
            right.Children.Add(Section(() =>
            {
                var h = new StackPanel();
                var c = Ui.Panel(h, tr("Wii U on the network"), tr("Games can go straight to the Wii U's SD card. On the Wii U: Aroma with the ftpiiu plugin on (L + D-Pad Down + Minus opens the plugin menu). Its address is shown there."));
                var field = Ui.Field(app.S("wiiuAddress"), "192.168.1.23", 170);
                field.LostKeyboardFocus += (s, e) => app.Call("setWiiuAddress", field.Text);
                c.Children.Add(Flow(field, P(tr("Test"), "secondary", () => { app.Call("setWiiuAddress", field.Text); app.Call("testWiiu"); }), P(tr("Find Wii U"), "secondary", () => app.Call("findWiiu"))));
                if (app.S("wiiuState").Length > 0) c.Children.Add(Ui.Text(tr(app.S("wiiuState")), 12, "muted"));
                return h;
            }, "wiiuAddress", "wiiuState"));
            left.Children.Add(Section(() =>
            {
                var h = new StackPanel();
                var c = Ui.Panel(h, tr("Storage"), null);
                Ui.Row(c, tr("Build folder"), app.S("buildText"), null, false, P(tr("Folder"), "secondary", () => app.Call("chooseBuild"), !app.B("building")),
                    Visible(P(tr("Default"), "secondary", () => app.Call("defaultBuild"), !app.B("building")), app.B("buildCustom")));
                Ui.Row(c, tr("Parallel SD builds"), "", null, true,
                    P(app.B("parallelBuilds") ? tr("On") : tr("Off"), "secondary",
                      () => app.Call("setParallelBuilds", !app.B("parallelBuilds")), !IsBusy()));
                return h;
            }, "buildText", "buildCustom", "building", "parallelBuilds", "queueRunning"));
            right.Children.Add(Section(() =>
            {
                var h = new StackPanel();
                var c = Ui.Panel(h, tr("Updates"), null);
                var st = app.S("updateState");
                var sub = st == "checking" ? tr("Checking...") : st == "none" ? tr("Up to date.") : st == "downloading" || st == "unpacking" ? tr("The update is downloading.")
                        : st == "ready" || st == "restarting" ? tr("The update is ready.") : st == "available" || st == "failed" ? tr("An update is out.") : "";
                Ui.Row(c, app.S("releaseTag").Length > 0 ? "3DS2U " + app.S("version") : tr("A test build"), sub, null, false,
                    P(tr("Check for updates"), "secondary", () => app.Call("checkUpdate"), st != "checking"));
                if (app.B("updateSetAside")) c.Children.Add(Note(tr("An update didn't start on this PC before and was set aside. Check for updates to try it again.")));
                c.Children.Add(Line(P(tr("About and licences"), "ghost", () => app.Call("about"))));
                return h;
            }, "updateState", "releaseTag", "version", "updateSetAside"));
        }

        // ================================================================ help
        void HelpPage(StackPanel col)
        {
            ContentControl list = null;
            var head = new DockPanel { Margin = new Thickness(0, 0, 0, 18) };
            var search = Ui.Field(helpQuery, tr("Search help"), 240, q => { helpQuery = q; if (list != null) Refresh(list); });
            search.Height = 40;
            DockPanel.SetDock(search, System.Windows.Controls.Dock.Right);
            head.Children.Add(search);
            head.Children.Add(Section(() =>
            {
                var t = Ui.Text(app.L("faq").Length > 0 ? tr("Questions and answers. Click one to open it.") : tr("No questions and answers came with this copy of the builder."), 14, "muted");
                t.VerticalAlignment = VerticalAlignment.Center;
                return t;
            }, "faq"));
            col.Children.Add(head);
            list = Live(() =>
            {
                var holder = new Grid { Margin = new Thickness(0, 0, 0, 18) };
                holder.Children.Add(Ui.Glass(26, false));
                var inner = new StackPanel();
                var faq = app.L("faq");
                int shown = 0;
                for (int i = 0; i < faq.Length; i++)
                {
                    string q = Conv.F(faq[i], "q"), a = Conv.F(faq[i], "a");
                    if (helpQuery.Length > 0 && !(q + " " + a).ToLower().Contains(helpQuery.ToLower())) continue;
                    int index = i;
                    bool open = openFaq == i;
                    var item = new StackPanel();
                    var head2 = new Grid { MinHeight = 52, Cursor = Cursors.Hand, Background = Brushes.Transparent };
                    if (shown++ > 0) head2.Children.Add(new Border { Height = 1, Background = Pal.B("line"), VerticalAlignment = VerticalAlignment.Top });
                    var ql = Ui.Text(q, 15, "text", FontWeights.SemiBold); ql.Margin = new Thickness(20, 12, 60, 12); ql.VerticalAlignment = VerticalAlignment.Center;
                    head2.Children.Add(ql);
                    var pm = Ui.Text(open ? "−" : "+", 20, "muted", null, false, false); pm.HorizontalAlignment = HorizontalAlignment.Right; pm.VerticalAlignment = VerticalAlignment.Center; pm.Margin = new Thickness(0, 0, 20, 0);
                    head2.Children.Add(pm);
                    head2.MouseLeftButtonUp += (s, e) => { Ui.Sound("select"); openFaq = open ? -1 : index; Refresh(list); };
                    item.Children.Add(head2);
                    if (open) { var at = Ui.Text(a, 14, "muted"); at.Margin = new Thickness(20, 0, 20, 16); item.Children.Add(at); }
                    inner.Children.Add(item);
                }
                holder.Children.Add(inner);
                return holder;
            }, "faq");
            col.Children.Add(list);
            col.Children.Add(Line(P(tr("About and licences"), "ghost", () => app.Call("about"))));
        }
    }
}

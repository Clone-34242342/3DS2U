// The 3DS2U window, 2.0. `app` (gui.py's App) holds what it shows and does what its buttons ask; `T` is the theme: fonts, and the
// light and dark colours of this window under T.modern. A console launcher's look: soft colour behind frosted glass, a bar on top with the page,
// a dock of the pages at the bottom, and a ring of colour round what's chosen. Pages: your games (the library), the open game,
// builds (the running one, the queue and the history), the compatibility list, settings and help. It plays a click for what's pressed and
// an ambient loop behind it (sounds.py), each switched in Settings. The layout follows the window's size; questions come up inside the window.
// Every text the window shows goes through tr(), which looks it up in app.strings (lang/<code>.json): missing ones stay English.
import QtQuick
import QtQuick.Window
import QtQuick.Layouts
import QtQuick.Controls.Basic
import QtQuick.Effects

ApplicationWindow {
    id: win
    width: 1280
    height: 720
    minimumWidth: 960
    minimumHeight: 540
    visible: false  // gui.run() sizes it to its screen and shows it, so a check can load it unseen
    title: "3DS2U"
    font.family: T.font
    color: pal.bgBottom

    readonly property var pal: app.dark ? T.modern.dark : T.modern.light
    readonly property bool blocked: dialogLayer.visible  // the shortcuts and the pages wait while a question is open
    property string page: "game"
    onPageChanged: app.playSound("page")
    readonly property bool restarting: app.updateState === "restarting"
    readonly property bool busy: app.building || app.queueRunning || restarting  // the game controls wait while a build runs or the new version starts
    property bool showLog: false
    property int openFaq: -1
    readonly property bool narrow: width < 1100
    readonly property bool lite: app.liteGraphics
    readonly property bool needsOtp: app.outputFormat === "wup" || app.outputFormat === "wup-update"
    readonly property bool needsSystem: !app.outputFormat.startsWith("launcher-") && (app.outputFormat !== "homebrew" || app.homebrewParts === "full")
    readonly property bool missingFiles: (needsOtp && !app.otpOk) || (needsSystem && !app.sysOk) || (app.keysNeeded && !app.keysOk)
    property Item lastFocus: null
    onActiveFocusItemChanged: if (activeFocusItem && !blocked) lastFocus = activeFocusItem
    onBlockedChanged: if (!blocked) Qt.callLater(() => { if (lastFocus && lastFocus.visible && lastFocus.enabled) lastFocus.forceActiveFocus() })

    // a build that starts shows itself; a build with nowhere to go shows where to choose it
    readonly property bool building: app.building
    onBuildingChanged: if (building) page = "builds"
    Connections {
        target: app
        function onDestWanted() { win.page = "game"; gamePage.destinationOpen = true }
    }

    function tr(s) { const t = app.strings[s]; return t ? t : s }
    function statusTone(st) { return st === "Complete" || st === "Plays" ? "ok" : st === "Limited" ? "warn" : "idle" }
    function stTr(st) { return tr(st) }
    readonly property var pages_: [
        { id: "games", label: tr("Your games"), glyph: "▦" },
        { id: "game", label: tr("Build a game"), glyph: "+" },
        { id: "builds", label: tr("Builds"), glyph: "▶" },
        { id: "compat", label: tr("Compatibility"), glyph: "✓" },
        { id: "settings", label: tr("Settings"), glyph: "≡" },
        { id: "help", label: tr("Help"), glyph: "?" }
    ]
    readonly property string pageTitle: (pages_.find(p => p.id === page) || pages_[0]).label

    // ---------------------------------------------------------------- pieces
    // what makes a control pressable: the mouse, Tab focus, Return and Space, a ring when it has focus, a name for screen readers, and a click
    component Hit: MouseArea {
        id: h
        property string name
        property string description
        property real ringRadius: 10
        property int role: Accessible.Button
        property bool checked: false
        property string sound: "select"
        signal activated
        function press() { if (h.sound) app.playSound(h.sound); h.activated() }
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        activeFocusOnTab: enabled
        onClicked: h.press()
        onActiveFocusChanged: if (activeFocus) app.playSound("move")
        Keys.onReturnPressed: h.press()
        Keys.onEnterPressed: h.press()
        Keys.onSpacePressed: h.press()
        Accessible.role: h.role
        Accessible.name: h.name
        Accessible.description: h.description
        Accessible.focusable: true
        Accessible.checkable: h.role === Accessible.RadioButton || h.role === Accessible.PageTab || h.role === Accessible.CheckBox
        Accessible.checked: h.checked
        Accessible.onPressAction: h.press()
        Ring { anchors.margins: -4; radius: h.ringRadius + 4; visible: h.activeFocus }
    }

    // the ring of colour round what's chosen: cyan into violet into pink
    component Ring: Item {
        id: ringItem
        property real radius: 0
        anchors.fill: parent
        Loader {
            anchors.fill: parent
            active: ringItem.visible && !win.lite
            sourceComponent: ringFace
        }
        Rectangle {
            anchors.fill: parent
            visible: win.lite
            radius: ringItem.radius
            color: "transparent"
            border.width: 3
            border.color: pal.ring2
        }
    }
    Component {
        id: ringFace
        Item {
        anchors.fill: parent
        readonly property real radius: parent && parent.parent ? parent.parent.radius : 0
        Rectangle {
            id: grad
            anchors.fill: parent
            radius: parent.radius
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0; color: pal.ring1 }
                GradientStop { position: 0.5; color: pal.ring2 }
                GradientStop { position: 1; color: pal.ring3 }
            }
        }
        Rectangle {
            id: edge
            anchors.fill: parent
            radius: parent.radius
            color: "transparent"
            border.width: 3
            border.color: "white"
        }
        ShaderEffectSource { id: gradTex; anchors.fill: parent; sourceItem: grad; hideSource: true; live: true; visible: false }
        ShaderEffectSource { id: edgeTex; anchors.fill: parent; sourceItem: edge; hideSource: true; live: true; visible: false }
        MultiEffect { anchors.fill: parent; source: gradTex; maskEnabled: true; maskSource: edgeTex; maskThresholdMin: 0.5; maskSpreadAtMin: 0.2 }
        }
    }

    component Tip: ToolTip {
        id: tip
        delay: 500
        contentItem: Label { text: tip.text; color: pal.text; font.pixelSize: 13; wrapMode: Text.Wrap }
        background: Rectangle { radius: 12; color: pal.glassStrong; border.color: pal.glassLine }
    }

    // frosted glass: a soft shadow, a white wash and a light rim
    component Glass: Item {
        id: gl
        property real radius: 24
        property bool strong: false
        property bool shadow: true
        Rectangle {
            id: gshape
            anchors.fill: parent
            radius: gl.radius
            color: gl.strong ? pal.glassStrong : pal.glass
            border.color: pal.glassLine
            border.width: 1.5
        }
        MultiEffect {
            source: gshape; anchors.fill: gshape
            visible: gl.shadow && !win.lite
            shadowEnabled: true; shadowColor: pal.shadow; shadowBlur: 0.8; shadowVerticalOffset: 4; blurMax: 24
            z: -1
        }
    }

    // a button: a pill of glass. primary (filled), secondary, danger, ghost (text only) or chip (a choice among several; `selected` rings it)
    component Btn: Item {
        id: b
        property string text
        property string tone: "secondary"
        property bool selected: false
        property bool compact: false
        property string accessibleName: text
        property string tip
        property int role: Accessible.Button
        property string sound: tone === "danger" ? "back" : "select"
        readonly property bool hasFocus: hit.activeFocus
        function focusIn() { hit.forceActiveFocus() }
        signal clicked
        objectName: "pill"  // test_window.py checks every button has a name
        readonly property bool filled: tone === "primary"
        implicitWidth: Math.max(compact ? 56 : 88, lab.implicitWidth + (compact ? 26 : 36))
        implicitHeight: compact ? 34 : 44
        opacity: enabled || win.blocked ? 1 : 0.45
        scale: hit.pressed ? 0.96 : hit.containsMouse && enabled ? 1.03 : 1
        Behavior on scale { NumberAnimation { duration: 90 } }
        Rectangle {
            anchors.fill: parent
            radius: height / 2
            visible: b.tone !== "ghost" || hit.containsMouse
            gradient: b.filled ? fillGrad : null
            Gradient {
                id: fillGrad
                orientation: Gradient.Horizontal
                GradientStop { position: 0; color: pal.ring1 }
                GradientStop { position: 1; color: pal.ring2 }
            }
            color: b.tone === "danger" ? pal.dangerBg : b.tone === "ghost" ? pal.hover
                 : b.tone === "chip" && b.selected ? pal.glassStrong : hit.containsMouse ? pal.glassStrong : pal.glass
            border.color: b.filled || b.tone === "danger" ? "transparent" : pal.glassLine
            border.width: 1.5
        }
        Ring { radius: height / 2; visible: b.tone === "chip" && b.selected }
        Label {
            id: lab
            anchors.centerIn: parent
            width: Math.min(implicitWidth, b.width - 14)
            horizontalAlignment: Text.AlignHCenter
            elide: Text.ElideRight
            text: b.text
            color: b.filled ? "#ffffff" : b.tone === "danger" ? pal.dangerFg : b.tone === "ghost" ? pal.accentText : pal.text
            font.family: T.display
            font.pixelSize: b.compact ? 14 : 16
            font.weight: Font.Bold
        }
        Hit { id: hit; name: b.accessibleName; description: b.tip; role: b.role; checked: b.selected; sound: b.sound; ringRadius: b.height / 2; onActivated: b.clicked() }
        Tip { visible: hit.containsMouse && b.tip.length > 0; text: b.tip }
    }

    // an on/off switch
    component Toggle: Item {
        id: tg
        property bool on: false
        property string accessibleName
        signal toggled(bool on)
        implicitWidth: 54; implicitHeight: 30
        Rectangle {
            anchors.fill: parent; radius: height / 2
            gradient: tg.on ? onGrad : null
            Gradient { id: onGrad; orientation: Gradient.Horizontal; GradientStop { position: 0; color: pal.ring1 } GradientStop { position: 1; color: pal.ring2 } }
            color: pal.track
            Rectangle {
                width: 24; height: 24; radius: 12; y: 3
                x: tg.on ? parent.width - width - 3 : 3
                color: "#ffffff"
                Behavior on x { NumberAnimation { duration: 140; easing.type: Easing.OutBack } }
            }
        }
        Hit { name: tg.accessibleName; role: Accessible.CheckBox; checked: tg.on; ringRadius: 15; onActivated: tg.toggled(!tg.on) }
    }

    // a status badge: ok (green), warn (amber), idle (grey), bad (red), info (the accent)
    component Badge: Rectangle {
        id: bd
        property string text
        property string tone: "idle"
        implicitWidth: bl.implicitWidth + 18
        implicitHeight: 24
        radius: 12
        color: tone === "ok" ? pal.okBg : tone === "warn" ? pal.warnBg : tone === "bad" ? pal.dangerBg : tone === "info" ? pal.navActive : pal.idleBg
        Label {
            id: bl
            anchors.centerIn: parent
            text: bd.text
            font.pixelSize: 12; font.weight: Font.Bold
            color: bd.tone === "ok" ? pal.okFg : bd.tone === "warn" ? pal.warnFg : bd.tone === "bad" ? pal.dangerFg : bd.tone === "info" ? pal.accentText : pal.idleFg
        }
    }

    // a picture with rounded corners, or the game's name on a colour when there's none
    component RoundImage: Item {
        id: ri
        property string source
        property real radius: 16
        property string fallback
        Rectangle {
            anchors.fill: parent; radius: ri.radius
            visible: img.status !== Image.Ready
            gradient: Gradient {
                GradientStop { position: 0; color: pal.ring1 }
                GradientStop { position: 1; color: pal.ring2 }
            }
            Label {
                anchors.fill: parent; anchors.margins: 10
                text: ri.fallback; color: "#ffffff"
                font.family: T.display; font.pixelSize: Math.max(11, ri.height / 10); font.weight: Font.Bold
                wrapMode: Text.WordWrap; verticalAlignment: Text.AlignBottom; elide: Text.ElideRight
            }
        }
        Image {
            id: img
            anchors.fill: parent
            source: ri.source
            fillMode: Image.PreserveAspectCrop; smooth: true; mipmap: true; asynchronous: true
            // a picture that can't be read is said in window.log (gui.start_logging), with the start of its address
            onStatusChanged: if (status === Image.Error) console.warn("picture could not be shown: " + String(source).slice(0, 80))
        }
        // The rounded corners: the picture and a rounded shape, each through a ShaderEffectSource that hides it and is redrawn as it changes.
        // Hidden layered items (visible: false) were used before, and the pictures went blank after a while on a tester's PC (2026-11-30).
        Rectangle { id: mask; anchors.fill: parent; radius: ri.radius; color: "white" }
        ShaderEffectSource { id: imgTex; anchors.fill: parent; sourceItem: img; hideSource: !win.lite; live: true; visible: false }
        ShaderEffectSource { id: maskTex; anchors.fill: parent; sourceItem: mask; hideSource: true; live: true; visible: false }
        MultiEffect { anchors.fill: parent; source: imgTex; maskEnabled: true; maskSource: maskTex; maskThresholdMin: 0.5; maskSpreadAtMin: 0.2; visible: !win.lite && img.status === Image.Ready }
    }

    // a page: a scrolling column, centred and at most 1160 wide
    component Page: Flickable {
        id: pg
        default property alias content: col.data
        property alias spacing: col.spacing
        contentHeight: col.implicitHeight + 40
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        flickDeceleration: 4200
        maximumFlickVelocity: 8500
        ScrollBar.vertical: ScrollBar {
            objectName: pg.objectName === "gamesPage" ? "gamesScrollBar" : "pageScrollBar"
            policy: pg.contentHeight > pg.height ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
            width: 18
            background: Rectangle { radius: 9; color: pal.track; opacity: 0.55 }
            contentItem: Rectangle { radius: 9; color: parent.pressed ? pal.ring2 : pal.accent; opacity: parent.active ? 0.95 : 0.68 }
        }
        ColumnLayout {
            id: col
            width: Math.min(1160, pg.width - (win.narrow ? 40 : 80))
            x: (pg.width - width) / 2
            y: 14
            spacing: 18
        }
    }

    // a page's title and what it's for, with buttons on the right
    component Header: Item {
        id: hd
        property string title
        property string sub
        default property alias actions: act.data
        Layout.fillWidth: true
        implicitHeight: Math.max(tcol.implicitHeight, act.implicitHeight)
        ColumnLayout {
            id: tcol
            anchors.left: parent.left; anchors.right: act.left; anchors.rightMargin: 16
            spacing: 2
            Label { text: hd.title; visible: false; color: pal.text; font.family: T.display; font.pixelSize: 30; font.weight: Font.Bold; Layout.fillWidth: true; elide: Text.ElideRight }
            Label { text: hd.sub; visible: text.length > 0; color: pal.muted; font.pixelSize: 14; wrapMode: Text.WordWrap; Layout.fillWidth: true }
        }
        Row { id: act; anchors.right: parent.right; anchors.bottom: parent.bottom; spacing: 8 }
    }

    // a panel: a card of frosted glass with a title
    component Panel: Item {
        id: pn
        property string title
        property string sub
        property real padding: 22
        default property alias content: pc.data
        Layout.fillWidth: true
        implicitHeight: pc.implicitHeight + 2 * padding
        Glass { anchors.fill: parent; radius: 26 }
        ColumnLayout {
            id: pc
            x: pn.padding; y: pn.padding
            width: pn.width - 2 * pn.padding
            spacing: 10
            Label { visible: pn.title.length > 0; text: pn.title; color: pal.text; font.family: T.display; font.pixelSize: 20; font.weight: Font.Bold; Layout.fillWidth: true; wrapMode: Text.WordWrap }
            Label { visible: pn.sub.length > 0; text: pn.sub; color: pal.muted; font.pixelSize: 13; Layout.fillWidth: true; wrapMode: Text.WordWrap }
        }
    }

    // a line in a panel: a dot, what it is, what's chosen, and buttons on the right
    component SRow: Item {
        id: sr
        property string title
        property string sub
        property string dot: ""  // "", ok, bad or idle
        property bool line: true
        property bool mono: false
        default property alias trailing: trail.data
        Layout.fillWidth: true
        implicitHeight: Math.max(56, tcol.implicitHeight + 20, trail.implicitHeight + 14)
        Rectangle { visible: sr.line; width: parent.width; height: 1; color: pal.line }
        Rectangle {
            id: dotMark
            visible: sr.dot.length > 0
            width: 12; height: 12; radius: 6
            anchors.verticalCenter: parent.verticalCenter
            color: sr.dot === "ok" ? pal.okDot : sr.dot === "bad" ? pal.red : pal.track
            border.color: "#ffffff"; border.width: 2
        }
        ColumnLayout {
            id: tcol
            anchors.left: parent.left; anchors.leftMargin: sr.dot.length > 0 ? 24 : 0
            anchors.right: trail.left; anchors.rightMargin: 12
            anchors.verticalCenter: parent.verticalCenter
            spacing: 1
            Label { text: sr.title; color: pal.text; font.family: T.display; font.pixelSize: 15; font.weight: Font.Bold; Layout.fillWidth: true; wrapMode: Text.WordWrap }
            Label {
                text: sr.sub; visible: text.length > 0; color: pal.muted
                font.pixelSize: 13; font.family: sr.mono ? T.mono : T.font
                Layout.fillWidth: true; wrapMode: Text.Wrap
            }
        }
        Row { id: trail; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; spacing: 8 }
    }

    component Bar: Rectangle {
        property real value: 0
        implicitHeight: 14
        radius: 7
        color: pal.track
        Rectangle {
            width: Math.max(height, parent.width * Math.max(0, Math.min(1, parent.value))); height: parent.height; radius: parent.radius
            visible: parent.value > 0
            gradient: Gradient { orientation: Gradient.Horizontal; GradientStop { position: 0; color: pal.ring1 } GradientStop { position: 1; color: pal.ring2 } }
        }
    }

    component LogPanel: Rectangle {
        Layout.fillWidth: true
        implicitHeight: 240
        radius: 18
        color: pal.logBg
        ScrollView {
            anchors.fill: parent
            anchors.margins: 12
            TextArea {
                readOnly: true
                text: app.log
                color: pal.logText
                font.family: T.mono
                font.pixelSize: 12
                wrapMode: TextEdit.NoWrap
                background: null
                selectByMouse: true
                onTextChanged: cursorPosition = length
            }
        }
    }

    // a newer release, from its offer to its being ready (gui.py's updater part)
    component UpdateCard: Panel {
        id: uc
        readonly property string st: app.updateState
        visible: ["available", "downloading", "unpacking", "ready", "restarting", "failed"].indexOf(st) >= 0
        title: st === "failed" ? tr("The update stopped") : tr("An update is out") + (app.updateTitle ? ": " + app.updateTitle : "")
        Label {
            Layout.fillWidth: true
            visible: text.length > 0
            text: uc.st === "available" ? app.updateNotes
                : uc.st === "downloading" ? tr("Downloading...") + " " + app.updateProgress + "%"
                : uc.st === "unpacking" ? tr("Unpacking...")
                : uc.st === "ready" ? tr("Ready. It opens the next time you start the Builder.")
                : app.updateMessage
            textFormat: Text.PlainText  // release notes are Markdown from GitHub: shown as text, so no picture is fetched
            color: pal.muted; font.pixelSize: 13; wrapMode: Text.WordWrap
            maximumLineCount: uc.st === "available" ? 3 : 8
            elide: Text.ElideRight
        }
        Bar { Layout.fillWidth: true; value: app.updateProgress / 100; visible: uc.st === "downloading" || uc.st === "unpacking" }
        Row {
            spacing: 8
            visible: uc.st !== "unpacking" && uc.st !== "restarting"
            Btn { text: tr("Update"); accessibleName: "Download the update"; tone: "primary"; visible: uc.st === "available"; onClicked: app.startUpdate() }
            Btn { text: tr("Restart now"); accessibleName: "Restart into the new version"; tone: "primary"; visible: uc.st === "ready"; enabled: !app.building; onClicked: app.restartForUpdate() }
            Btn { text: tr("Try again"); accessibleName: "Try the update again"; tone: "primary"; visible: uc.st === "failed"; onClicked: app.startUpdate() }
            Btn { text: tr("Cancel"); accessibleName: "Cancel the download"; tone: "danger"; visible: uc.st === "downloading"; onClicked: app.cancelUpdate() }
            Btn { text: tr("Later"); accessibleName: "Update later"; visible: uc.st !== "downloading"; onClicked: app.laterUpdate() }
        }
    }

    // a key on the keyboard, drawn as a round cap, beside what it does
    component KeyHint: Row {
        property string key
        property string label
        spacing: 6
        Rectangle {
            width: Math.max(26, kl.implicitWidth + 12); height: 26; radius: 13
            color: "transparent"; border.color: pal.text; border.width: 2
            anchors.verticalCenter: parent.verticalCenter
            Label { id: kl; anchors.centerIn: parent; text: parent.parent.key; color: pal.text; font.pixelSize: 11; font.weight: Font.Bold }
        }
        Label { text: parent.label; color: pal.text; font.family: T.display; font.pixelSize: 16; font.weight: Font.Bold; anchors.verticalCenter: parent.verticalCenter }
    }

    // ---------------------------------------------------------------- behind everything: soft colour, slowly drifting, and the open game's art
    Item {
        id: backdrop
        anchors.fill: parent
        Rectangle {
            anchors.fill: parent
            gradient: Gradient {
                GradientStop { position: 0; color: pal.bgTop }
                GradientStop { position: 1; color: pal.bgBottom }
            }
        }
        Image {
            anchors.fill: parent
            source: app.hasGame ? (app.tileUrl || app.icon) : ""
            fillMode: Image.PreserveAspectCrop
            opacity: 0.22
            visible: false
            id: backArt
        }
        MultiEffect { anchors.fill: parent; source: backArt; blurEnabled: true; blur: 1; blurMax: 64; opacity: 0.35; visible: !win.lite && app.hasGame && backArt.status === Image.Ready }
        Repeater {
            model: [
                { c: pal.bubble1, s: 520, x: 0.08, y: 0.18, dx: 60, dy: 40, t: 21000 },
                { c: pal.bubble2, s: 440, x: 0.78, y: 0.12, dx: -50, dy: 60, t: 26000 },
                { c: pal.bubble3, s: 380, x: 0.62, y: 0.78, dx: 70, dy: -40, t: 23000 },
                { c: pal.bubble1, s: 300, x: 0.28, y: 0.86, dx: -40, dy: -50, t: 29000 }
            ].filter(() => !win.lite)
            Rectangle {
                required property var modelData
                width: modelData.s; height: width; radius: width / 2
                color: modelData.c
                opacity: 0.45
                x: win.width * modelData.x - width / 2
                y: win.height * modelData.y - height / 2
                layer.enabled: true
                layer.effect: MultiEffect { blurEnabled: true; blur: 1; blurMax: 64 }
                transform: Translate {
                    id: drift
                    SequentialAnimation on x {
                        loops: Animation.Infinite; running: true
                        NumberAnimation { to: modelData.dx; duration: modelData.t; easing.type: Easing.InOutSine }
                        NumberAnimation { to: 0; duration: modelData.t; easing.type: Easing.InOutSine }
                    }
                    SequentialAnimation on y {
                        loops: Animation.Infinite; running: true
                        NumberAnimation { to: modelData.dy; duration: modelData.t * 1.3; easing.type: Easing.InOutSine }
                        NumberAnimation { to: 0; duration: modelData.t * 1.3; easing.type: Easing.InOutSine }
                    }
                }
            }
        }
    }

    // ---------------------------------------------------------------- the window
    Item {
        id: pages
        objectName: "pages"  // test_window.py checks it is out of reach under a question
        anchors.fill: parent
        enabled: !win.blocked

        // ---- the bar on top: the builder, the page, whether its files are there, and the time
        Item {
            id: topBar
            width: parent.width
            height: 96
            // left: the Builder
            Item {
                x: 18; y: 18
                width: logoRow.implicitWidth + 30; height: 60
                Glass { anchors.fill: parent; radius: 30; strong: true }
                Row {
                    id: logoRow
                    anchors.centerIn: parent
                    spacing: 10
                    Image { source: appIcon; width: 44; height: 44; fillMode: Image.PreserveAspectFit; smooth: true; mipmap: true; Accessible.ignored: true; anchors.verticalCenter: parent.verticalCenter }
                    Row {
                        anchors.verticalCenter: parent.verticalCenter
                        Label { text: "3DS"; color: pal.red; font.family: T.display; font.pixelSize: 22; font.weight: Font.Black }
                        Label { text: "2U"; color: pal.accentText; font.family: T.display; font.pixelSize: 22; font.weight: Font.Black }
                    }
                }
            }
            // middle: the page
            Item {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 14
                width: Math.min(560, parent.width - 2 * 330); height: 68
                Glass { anchors.fill: parent; radius: 34; strong: true }
                Label {
                    anchors.centerIn: parent
                    width: parent.width - 40
                    horizontalAlignment: Text.AlignHCenter
                    elide: Text.ElideRight
                    text: win.pageTitle
                    color: pal.text; font.family: T.display; font.pixelSize: 30; font.weight: Font.Black
                }
            }

        }

        // ---- the dock at the bottom: the pages, with what the keys do on either side
        Item {
            id: dock
            width: parent.width
            height: 104
            anchors.bottom: parent.bottom
            Item {
                x: 18; anchors.verticalCenter: parent.verticalCenter
                visible: !win.narrow
                width: hintsL.implicitWidth + 32; height: 70
                Glass { anchors.fill: parent; radius: 22; strong: true }
                Column { id: hintsL; anchors.centerIn: parent; spacing: 6; KeyHint { key: "↵"; label: tr("Select") } KeyHint { key: "Tab"; label: tr("Move") } }
            }
            Row {
                anchors.centerIn: parent
                spacing: 14
                Repeater {
                    model: win.pages_
                    Item {
                        id: tileItem
                        required property var modelData
                        readonly property bool current: win.page === modelData.id
                        width: Math.max(89, Math.min(130, navText.implicitWidth + 22)); height: 60
                        y: current ? -6 : 0
                        Behavior on y { NumberAnimation { duration: 140; easing.type: Easing.OutBack } }
                        Glass { anchors.fill: parent; radius: 20; strong: tileItem.current }
                        Ring { radius: 20; visible: tileItem.current }
                        Label {
                            id: navText
                            anchors.centerIn: parent
                            width: Math.min(implicitWidth, parent.width - 12)
                            horizontalAlignment: Text.AlignHCenter
                            elide: Text.ElideRight
                            text: modelData.id === "game" ? tr("Build") : modelData.label
                            color: tileItem.current ? pal.accentText : pal.muted
                            font.pixelSize: 13; font.weight: Font.DemiBold
                        }
                        Rectangle {
                            visible: modelData.id === "builds" && (app.building || app.queuePending > 0)
                            anchors.right: parent.right; anchors.top: parent.top; anchors.margins: -4
                            width: Math.max(22, cl.implicitWidth + 12); height: 22; radius: 11
                            gradient: Gradient { GradientStop { position: 0; color: pal.ring2 } GradientStop { position: 1; color: pal.ring3 } }
                            Label { id: cl; anchors.centerIn: parent; text: app.building ? "●" + (app.queuePending ? " +" + app.queuePending : "") : app.queuePending; color: "#ffffff"; font.pixelSize: 11; font.weight: Font.Bold }
                        }
                        Hit { id: navHit; name: modelData.label; role: Accessible.PageTab; checked: tileItem.current; ringRadius: 20; sound: ""; onActivated: win.page = modelData.id }
                        Tip { visible: navHit.containsMouse; text: modelData.label }
                    }
                }
            }
            Item {
                anchors.right: parent.right; anchors.rightMargin: 18; anchors.verticalCenter: parent.verticalCenter
                visible: !win.narrow
                width: hintsR.implicitWidth + 32; height: 70
                Glass { anchors.fill: parent; radius: 22; strong: true }
                Column { id: hintsR; anchors.centerIn: parent; spacing: 6; KeyHint { key: "^O"; label: tr("Add game") } KeyHint { key: "F1"; label: tr("Help") } }
            }
        }

        Item {
            id: content
            anchors.top: topBar.bottom
            anchors.bottom: dock.top
            anchors.left: parent.left
            anchors.right: parent.right

            // ---------------- your games
            Page {
                id: gamesPage
                objectName: "gamesPage"
                anchors.fill: parent
                visible: win.page === "games"
                property string query: ""
                property bool listMode: app.libraryList
                readonly property var shown: app.library.slice().reverse().filter(g => !query || g.name.toLowerCase().indexOf(query.toLowerCase()) >= 0)
                Shortcut { sequence: "Home"; context: Qt.WindowShortcut; enabled: win.page === "games" && !gamesSearch.activeFocus && !gamesFtpAddress.activeFocus; onActivated: gamesPage.contentY = 0 }
                Shortcut { sequence: "End"; context: Qt.WindowShortcut; enabled: win.page === "games" && !gamesSearch.activeFocus && !gamesFtpAddress.activeFocus; onActivated: gamesPage.contentY = Math.max(0, gamesPage.contentHeight - gamesPage.height) }
                Shortcut { sequence: "PgUp"; context: Qt.WindowShortcut; enabled: win.page === "games" && !gamesSearch.activeFocus && !gamesFtpAddress.activeFocus; onActivated: gamesPage.contentY = Math.max(0, gamesPage.contentY - gamesPage.height * 0.9) }
                Shortcut { sequence: "PgDown"; context: Qt.WindowShortcut; enabled: win.page === "games" && !gamesSearch.activeFocus && !gamesFtpAddress.activeFocus; onActivated: gamesPage.scrollLibrary(gamesPage.height * 0.9) }
                function scrollLibrary(delta) {
                    contentY = Math.max(0, Math.min(contentHeight - height, contentY + delta))
                }
                WheelHandler {
                    target: null
                    acceptedDevices: PointerDevice.Mouse
                    onWheel: event => {
                        const delta = event.pixelDelta.y || event.angleDelta.y * 1.8
                        if (!delta) {
                            event.accepted = false
                            return
                        }
                        gamesPage.cancelFlick()
                        gamesPage.scrollLibrary(-delta)
                        event.accepted = true
                    }
                }
                UpdateCard { }
                Panel {
                    padding: 14
                    Flow {
                        Layout.fillWidth: true
                        spacing: 8
                        TextField {
                            id: gamesSearch
                            width: 190; height: 44
                            placeholderText: tr("Search games")
                            Accessible.name: tr("Search games")
                            color: pal.text; placeholderTextColor: pal.muted
                            font.pixelSize: 15
                            leftPadding: 18
                            background: Rectangle { radius: 22; color: pal.glass; border.color: parent.activeFocus ? pal.ring2 : pal.glassLine; border.width: 1.5 }
                            onTextChanged: gamesPage.query = text
                        }
                        Btn { text: tr("Scan a folder"); enabled: !win.busy; onClicked: app.scanFolder() }
                        Btn { text: tr("Scan emulator games"); enabled: !win.busy; onClicked: app.scanEmulatorGames() }
                        Btn { text: tr("Scan 3DS NAND"); enabled: !win.busy; onClicked: app.scanNand() }
                        Btn {
                            text: tr("Build 3DS HOME"); enabled: !win.busy
                            onClicked: { app.chooseHomeMenu(); if (app.homeMenu) win.page = "game" }
                        }
                        Btn { text: "+ " + tr("Add game"); accessibleName: tr("Add game"); tone: "primary"; enabled: !win.busy; onClicked: { app.chooseGame(); if (app.hasGame) win.page = "game" } }
                        Btn { text: "▦"; tone: "chip"; selected: !gamesPage.listMode; accessibleName: tr("Show as tiles"); onClicked: app.setLibraryList(false) }
                        Btn { text: "☰"; tone: "chip"; selected: gamesPage.listMode; accessibleName: tr("Show as a list"); onClicked: app.setLibraryList(true) }
                    }
                }
                Panel {
                    padding: 14
                    title: tr("Destination")
                    Flow {
                        Layout.fillWidth: true
                        spacing: 8
                        enabled: !win.busy && !app.bulkScanning
                        Btn { text: tr("SD card"); tone: "chip"; selected: app.target === "card"; onClicked: app.setTarget("card") }
                        Btn { text: tr("Wii U FTP"); tone: "chip"; selected: app.target === "wiiu"; onClicked: app.setTarget("wiiu") }
                        TextField {
                            id: gamesFtpAddress
                            visible: app.target === "wiiu"
                            width: 160; height: 40
                            text: app.wiiuAddress
                            placeholderText: "192.168.1.23"
                            Accessible.name: tr("The Wii U's address")
                            color: pal.text; placeholderTextColor: pal.muted
                            background: Rectangle { radius: 8; color: pal.panel2; border.color: parent.activeFocus ? pal.accent : pal.line }
                            onEditingFinished: app.setWiiuAddress(text)
                        }
                        Btn { visible: app.target === "wiiu"; compact: true; text: tr("Find Wii U"); onClicked: app.findWiiu() }
                        Btn {
                            visible: app.target === "wiiu"
                            compact: true; text: tr("Test")
                            accessibleName: tr("Test the connection to the Wii U")
                            onClicked: { app.setWiiuAddress(gamesFtpAddress.text); app.testWiiu() }
                        }
                        Btn {
                            text: app.bulkScanning ? tr("Finding base manifests...") : tr("Update all from SD or FTP")
                            enabled: app.target === "card" || app.target === "wiiu"
                            onClicked: {
                                if (app.target === "wiiu" && gamesFtpAddress.text !== app.wiiuAddress)
                                    app.setWiiuAddress(gamesFtpAddress.text)
                                app.massUpdateGames()
                            }
                        }
                    }
                    Label {
                        Layout.fillWidth: true
                        text: app.target === "wiiu" && app.wiiuState ? tr(app.wiiuState) : app.destText
                        color: pal.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                    }
                }
                // the list: a big row of glass a game, the one under the mouse ringed
                ColumnLayout {
                    visible: gamesPage.listMode
                    Layout.fillWidth: true
                    spacing: 14
                    Repeater {
                        model: gamesPage.listMode ? gamesPage.shown : []
                        Item {
                            id: row
                            required property var modelData
                            Layout.fillWidth: true
                            implicitHeight: 142
                            HoverHandler { id: rowHover }
                            Glass { anchors.fill: parent; radius: 26; strong: rowHover.hovered || row.modelData.current }
                            Ring { radius: 26; visible: rowHover.hovered || row.modelData.current }
                            RoundImage {
                                x: 14; y: 14; width: 88; height: 88; radius: 18
                                source: row.modelData.cover || row.modelData.icon
                                fallback: row.modelData.name
                            }
                            ColumnLayout {
                                x: 120; anchors.verticalCenter: parent.verticalCenter
                                width: parent.width - 120 - rowRight.width - 30
                                spacing: 6
                                Label { text: row.modelData.name; color: pal.text; font.family: T.display; font.pixelSize: 24; font.weight: Font.Black; elide: Text.ElideRight; Layout.fillWidth: true }
                                Flow {
                                    Layout.fillWidth: true; spacing: 6
                                    Badge { text: "Wii U: " + stTr(row.modelData.status); tone: statusTone(row.modelData.status) }
                                    Badge { text: "Cemu: " + stTr(row.modelData.cemu || "Untested"); tone: statusTone(row.modelData.cemu || "Untested") }
                                    Badge { visible: !!row.modelData.stale; text: tr("Newer Builder: build again for its fixes"); tone: "info" }
                                }
                            }
                            Column {
                                id: rowRight
                                anchors.right: parent.right; anchors.rightMargin: 22; anchors.verticalCenter: parent.verticalCenter
                                width: Math.min(360, parent.width * 0.34)
                                spacing: 10
                                Row {
                                    anchors.right: parent.right
                                    spacing: 8
                                    Label {
                                        anchors.verticalCenter: parent.verticalCenter
                                        text: !row.modelData.lastWhen ? tr("Never built") : (row.modelData.lastOk ? tr("Built") : tr("Build failed")) + " " + row.modelData.lastWhen
                                        color: row.modelData.lastWhen && !row.modelData.lastOk ? pal.dangerFg : pal.text
                                        font.family: T.display; font.pixelSize: 15; font.weight: Font.Bold
                                    }
                                    Label { anchors.verticalCenter: parent.verticalCenter; text: row.modelData.lastOk ? "♛" : "◇"; color: row.modelData.lastOk ? "#e8b923" : pal.muted; font.pixelSize: 20 }
                                }
                                Bar { width: parent.width; value: row.modelData.lastOk ? 1 : row.modelData.status === "Plays" || row.modelData.status === "Complete" ? 0.66 : 0.12 }
                                ComboBox {
                                    width: parent.width
                                    property var formats: [
                                        { key: "wup", label: tr("WUP install") },
                                        { key: "wup-update-sd", label: tr("WUP update + SD shaders") },
                                        { key: "wup-update", label: tr("WUP update") },
                                        { key: "homebrew", label: tr("Homebrew") },
                                        { key: "launcher-module", label: tr("SD update · Binary") },
                                        { key: "launcher-both", label: tr("SD update · Both") }
                                    ]
                                    model: formats.map(format => format.label)
                                    currentIndex: formats.findIndex(format => format.key === row.modelData.outputFormat)
                                    enabled: !win.busy
                                    Accessible.name: tr("Build as") + ": " + row.modelData.name
                                    onActivated: index => app.setGameBuildFormat(row.modelData.path, formats[index].key)
                                }
                                Row {
                                    anchors.right: parent.right
                                    spacing: 6
                                    Btn { compact: true; text: tr("Options"); accessibleName: tr("Options") + ": " + row.modelData.name; enabled: !win.busy; onClicked: { win.page = "game"; Qt.callLater(app.openRecent, row.modelData.path) } }
                                    Btn { compact: true; tone: "primary"; text: !!row.modelData.built ? tr("Rebuild") : tr("Build"); accessibleName: (!!row.modelData.built ? tr("Rebuild") : tr("Build")) + ": " + row.modelData.name; enabled: !win.busy && !win.missingFiles; onClicked: app.rebuildGame(row.modelData.path) }
                                    Btn { compact: true; tone: "danger"; text: "✕"; implicitWidth: 34; accessibleName: tr("Remove from Your games") + ": " + row.modelData.name; enabled: !win.busy; onClicked: app.forgetGame(row.modelData.path) }
                                }
                            }
                        }
                    }
                    Label { visible: gamesPage.shown.length === 0; text: tr("Add a game"); color: pal.muted; font.pixelSize: 15 }
                }
                Flow {
                    id: grid
                    visible: !gamesPage.listMode
                    Layout.fillWidth: true
                    spacing: 16
                    readonly property int cols: Math.max(2, Math.floor((width + spacing) / (196 + spacing)))
                    readonly property real tileW: (width - (cols - 1) * spacing) / cols
                    Repeater {
                        model: gamesPage.shown
                        Rectangle {
                            id: tile
                            required property var modelData
                            width: grid.tileW
                            height: tileCol.implicitHeight + tileW() + 24
                            function tileW() { return grid.tileW - 20 }
                            radius: 26
                            color: "transparent"
                            HoverHandler { id: tileHover }
                            Glass { anchors.fill: parent; radius: 26; strong: tileHover.hovered || modelData.current }
                            Ring { radius: 26; visible: tileHover.hovered || modelData.current }
                            RoundImage {
                                x: 10; y: 10; width: tile.tileW(); height: width
                                radius: 12
                                source: modelData.cover || modelData.icon
                                fallback: modelData.name
                                Hit { enabled: !win.busy; name: tr("Open") + " " + modelData.name; ringRadius: 12; onActivated: { win.page = "game"; Qt.callLater(app.openRecent, modelData.path) } }
                            }
                            Btn {
                                x: tile.width - width - 16; y: 16
                                compact: true; tone: "danger"
                                text: "✕"; accessibleName: tr("Remove from Your games") + ": " + modelData.name
                                opacity: (tileHover.hovered || hasFocus) && !win.busy ? 1 : 0
                                enabled: !win.busy
                                implicitWidth: 32
                                onClicked: app.forgetGame(modelData.path)
                            }
                            ColumnLayout {
                                id: tileCol
                                x: 12; y: tile.tileW() + 18; width: tile.width - 24
                                spacing: 6
                                Label { text: modelData.name; color: pal.text; font.pixelSize: 14; font.weight: Font.DemiBold; elide: Text.ElideRight; Layout.fillWidth: true }
                                Flow {
                                    Layout.fillWidth: true; spacing: 6
                                    Badge { text: "Wii U: " + stTr(modelData.status); tone: statusTone(modelData.status) }
                                }
                                Label {
                                    Layout.fillWidth: true
                                    text: !modelData.lastWhen ? tr("Never built") : (modelData.lastOk ? tr("Built") : tr("Build failed")) + " " + modelData.lastWhen
                                    color: modelData.lastWhen && !modelData.lastOk ? pal.dangerFg : pal.muted; font.pixelSize: 12; elide: Text.ElideRight
                                }
                                Label {
                                    visible: !!modelData.stale
                                    Layout.fillWidth: true
                                    text: tr("Newer Builder: build again for its fixes")
                                    color: pal.accentText; font.pixelSize: 12; font.weight: Font.DemiBold; wrapMode: Text.WordWrap
                                }
                                ComboBox {
                                    Layout.fillWidth: true
                                    property var formats: [
                                        { key: "wup", label: tr("WUP install") },
                                        { key: "wup-update-sd", label: tr("WUP update + SD shaders") },
                                        { key: "wup-update", label: tr("WUP update") },
                                        { key: "homebrew", label: tr("Homebrew") },
                                        { key: "launcher-module", label: tr("SD update · Binary") },
                                        { key: "launcher-both", label: tr("SD update · Both") }
                                    ]
                                    model: formats.map(format => format.label)
                                    currentIndex: formats.findIndex(format => format.key === modelData.outputFormat)
                                    enabled: !win.busy
                                    Accessible.name: tr("Build as") + ": " + modelData.name
                                    onActivated: index => app.setGameBuildFormat(modelData.path, formats[index].key)
                                }
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 6
                                    Btn { Layout.fillWidth: true; Layout.preferredWidth: 1; compact: true; text: tr("Options"); accessibleName: tr("Options") + ": " + modelData.name; enabled: !win.busy; onClicked: { win.page = "game"; Qt.callLater(app.openRecent, modelData.path) } }
                                    Btn { Layout.fillWidth: true; Layout.preferredWidth: 1; compact: true; tone: "primary"; text: !!modelData.built ? tr("Rebuild") : tr("Build"); accessibleName: (modelData.built ? tr("Rebuild") : tr("Build")) + ": " + modelData.name; enabled: !win.busy && !win.missingFiles; onClicked: app.rebuildGame(modelData.path) }
                                }
                            }
                        }
                    }
                    Rectangle {
                        width: grid.tileW; height: Math.max(200, grid.tileW + 110)
                        radius: 16; color: "transparent"
                        border.color: pal.track; border.width: 2
                        ColumnLayout {
                            anchors.centerIn: parent; spacing: 4
                            Label { text: "+"; color: pal.accentText; font.pixelSize: 40; Layout.alignment: Qt.AlignHCenter }
                            Label { text: tr("Add a game"); color: pal.text; font.pixelSize: 14; font.weight: Font.DemiBold; Layout.alignment: Qt.AlignHCenter }
                            Label { text: tr("or drop its file here"); color: pal.muted; font.pixelSize: 12; Layout.alignment: Qt.AlignHCenter }
                        }
                        Hit { enabled: !win.busy; name: tr("Add a game"); ringRadius: 16; onActivated: { app.chooseGame(); if (app.hasGame) win.page = "game" } }
                    }
                }
            }

            // ---------------- the open game: its extras, saves, look and sound, where it goes, and the build
            Page {
                id: gamePage
                anchors.fill: parent
                visible: win.page === "game"
                property string tab: "extras"
                property bool optionsOpen: false
                property bool destinationOpen: false
                readonly property bool needsBase: app.outputFormat === "wup-update" || app.outputFormat.startsWith("launcher-")
                readonly property bool supportsFtp: app.outputFormat === "wup" || app.outputFormat === "wup-update"
                Panel {
                    visible: !app.hasGame
                    title: tr("Choose a 3DS game")
                    sub: tr("Drop a game file here or choose one to start a Wii U build.")
                    Row {
                        spacing: 8
                        Btn { text: tr("Choose a game"); tone: "primary"; enabled: !win.busy; onClicked: app.chooseGame() }
                        Btn { text: tr("Your games"); onClicked: win.page = "games" }
                        Btn { visible: win.missingFiles; text: tr("Open settings"); onClicked: win.page = "settings" }
                    }
                }
                Panel {
                    visible: !app.hasGame
                    title: tr("3DS HOME Menu")
                    sub: tr("Build the North American HOME Menu for Wii U or add themes to its SD card library.")
                    Flow {
                        Layout.fillWidth: true
                        spacing: 8
                        Btn { text: tr("Build 3DS HOME"); enabled: !win.busy; onClicked: app.chooseHomeMenu() }
                        Btn { text: tr("Import HOME theme"); enabled: !win.busy; onClicked: app.importHomeTheme() }
                    }
                }
                // the game: its art, name, results
                Panel {
                    visible: app.hasGame
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 20
                        RoundImage {
                            Layout.preferredWidth: gamePage.optionsOpen || gamePage.destinationOpen ? 64 : 112
                            Layout.preferredHeight: Layout.preferredWidth
                            Layout.alignment: Qt.AlignTop
                            radius: 14
                            source: app.tileUrl || app.icon
                            fallback: app.gameName
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 6
                            Label { text: app.gameName; color: pal.text; font.family: T.display; font.pixelSize: 24; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                            Label { text: app.meta + (app.maker ? "  ·  " + app.maker : ""); color: pal.muted; font.family: T.mono; font.pixelSize: 12; elide: Text.ElideMiddle; Layout.fillWidth: true }
                            Flow { spacing: 6; Layout.fillWidth: true; Badge { text: tr(app.badge); tone: app.known ? "ok" : "idle" } }
                            Label { visible: !gamePage.optionsOpen && !gamePage.destinationOpen; text: app.building ? app.detail : app.note; color: pal.muted; font.pixelSize: 13; wrapMode: Text.WordWrap; Layout.fillWidth: true; maximumLineCount: 3; elide: Text.ElideRight }
                        }
                        ColumnLayout {
                            Layout.alignment: Qt.AlignTop | Qt.AlignRight
                            Btn { Layout.alignment: Qt.AlignRight; text: tr("Change game"); enabled: !win.busy; onClicked: app.chooseGame() }
                            Btn { Layout.alignment: Qt.AlignRight; visible: app.homeMenu; text: tr("Change HOME export"); enabled: !win.busy; onClicked: app.chooseHomeMenuFile() }
                        }
                    }
                }
                Panel {
                    visible: app.hasGame
                    padding: 18
                    SRow {
                        line: false
                        title: tr("Output format")
                        ComboBox {
                            property var formats: [
                                { key: "wup", label: tr("WUP install") },
                                { key: "wup-update", label: tr("WUP update") },
                                { key: "homebrew", label: tr("Homebrew") },
                                { key: "launcher-module", label: tr("SD update · Binary") },
                                { key: "launcher-both", label: tr("SD update · Both") }
                            ].filter(format => !app.homeMenu || format.key !== "wup-update")
                            property var keys: formats.map(format => format.key)
                            model: formats.map(format => format.label)
                            currentIndex: keys.indexOf(app.outputFormat)
                            enabled: !win.busy
                            onActivated: index => app.setOutputFormat(keys[index])
                        }
                    }
                    SRow {
                        visible: gamePage.needsBase
                        title: tr("Installed base manifest")
                        sub: app.wupBaseText
                        Btn { compact: true; text: tr("Choose"); accessibleName: tr("Installed base manifest"); enabled: !win.busy; onClicked: app.chooseWupBase() }
                    }
                    SRow {
                        title: tr("Destination")
                        sub: app.destText
                        Btn {
                            compact: true
                            text: gamePage.destinationOpen ? tr("Close") : tr("Choose")
                            accessibleName: gamePage.destinationOpen ? tr("Close") : tr("Choose destination")
                            enabled: !win.busy
                            onClicked: {
                                gamePage.destinationOpen = !gamePage.destinationOpen
                                if (gamePage.destinationOpen && gamePage.supportsFtp && !app.wiiuAddress)
                                    app.findWiiu()
                            }
                        }
                    }
                    ColumnLayout {
                        visible: gamePage.destinationOpen
                        enabled: !win.busy
                        Layout.fillWidth: true
                        spacing: 6
                        SRow {
                            line: false
                            title: tr("A folder on this PC")
                            Btn { compact: true; text: tr("Choose folder"); onClicked: { if (app.chooseFolder()) gamePage.destinationOpen = false } }
                        }
                        SRow {
                            title: tr("SD card")
                            sub: !app.cards.length ? tr("No SD card found. Put one in, then look again.") : ""
                            Btn { compact: true; text: tr("Look again"); accessibleName: tr("Look again for SD cards"); onClicked: app.refreshCards() }
                        }
                        Flow {
                            Layout.fillWidth: true
                            spacing: 8
                            visible: app.cards.length > 0
                            Repeater {
                                model: app.cards
                                Btn {
                                    required property var modelData
                                    compact: true
                                    text: modelData.label
                                    selected: app.target === "card" && !!modelData.chosen
                                    onClicked: { app.pickCard(modelData.path); gamePage.destinationOpen = false }
                                }
                            }
                        }
                        SRow {
                            visible: gamePage.supportsFtp
                            title: tr("Straight to the Wii U, over the network")
                            sub: app.wiiuAddress ? app.wiiuAddress : tr("Set the Wii U's address in Settings")
                            Btn {
                                compact: true
                                text: app.wiiuAddress ? tr("Choose") : tr("Settings")
                                accessibleName: app.wiiuAddress ? tr("Straight to the Wii U, over the network") : tr("Wii U address settings")
                                onClicked: {
                                    if (app.wiiuAddress) {
                                        app.setTarget("wiiu")
                                        gamePage.destinationOpen = false
                                    } else {
                                        win.page = "settings"
                                    }
                                }
                            }
                        }
                        Btn { visible: gamePage.supportsFtp; compact: true; text: tr("Find Wii U over FTP"); onClicked: app.findWiiu() }
                        Label { visible: gamePage.supportsFtp && app.wiiuState.length > 0; Layout.fillWidth: true; text: app.wiiuState; color: pal.muted; wrapMode: Text.WordWrap }
                    }
                    SRow {
                        visible: app.homeMenu
                        title: tr("HOME Menu themes")
                        sub: tr("Copy a theme ZIP or CIA to the SD card, then select it in Change Theme.")
                        Btn { compact: true; text: tr("Import HOME theme"); enabled: !win.busy; onClicked: app.importHomeTheme() }
                    }
                    SRow {
                        visible: win.missingFiles
                        title: tr("Setup needed")
                        sub: [win.needsOtp && !app.otpOk ? tr("Wii U otp.bin") : "",
                              win.needsSystem && !app.sysOk ? tr("3DS system files") : "",
                              app.keysNeeded && !app.keysOk ? tr("3DS keys") : ""].filter(Boolean).join(" · ")
                        dot: "bad"
                        Btn { compact: true; text: tr("Open settings"); onClicked: win.page = "settings" }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        Btn {
                            text: gamePage.optionsOpen ? tr("Hide build options") : tr("Build options")
                            enabled: !win.busy
                            onClicked: gamePage.optionsOpen = !gamePage.optionsOpen
                        }
                        Item { Layout.fillWidth: true }
                        Btn {
                            visible: gamePage.optionsOpen
                            text: tr("Add to queue"); enabled: !win.busy; onClicked: app.enqueueBuild()
                        }
                        Btn {
                            implicitWidth: 170; implicitHeight: 46
                            text: app.homeMenu ? tr("Build HOME Menu") : tr("Build It!"); tone: "primary"; enabled: !win.busy
                            onClicked: app.build()
                        }
                    }
                }
                RowLayout {
                    visible: app.hasGame && gamePage.optionsOpen
                    Layout.fillWidth: true
                    // the tabs
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.alignment: Qt.AlignTop
                        implicitHeight: tabCol.implicitHeight
                        radius: 16
                        color: pal.panel
                        border.color: pal.line
                        enabled: !win.busy
                        ColumnLayout {
                            id: tabCol
                            width: parent.width
                            spacing: 0
                            Rectangle {
                                Layout.fillWidth: true
                                implicitHeight: tabFlow.implicitHeight + 16
                                color: pal.panel2
                                radius: 16
                                Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 16; color: pal.panel2 }
                                Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: pal.line }
                                Flow {
                                    id: tabFlow
                                    x: 8; y: 8; width: parent.width - 16
                                    spacing: 4
                                    Repeater {
                                        model: [
                                            { id: "extras", label: tr("Extras") }, { id: "saves", label: tr("Saves") },
                                            { id: "look", label: tr("Look and sound") }, { id: "output", label: tr("Output format") },
                                            { id: "adv", label: tr("Advanced") }
                                        ]
                                        Btn {
                                            required property var modelData
                                            text: modelData.label
                                            tone: "chip"; selected: gamePage.tab === modelData.id
                                            role: Accessible.PageTab
                                            onClicked: gamePage.tab = modelData.id
                                        }
                                    }
                                }
                            }
                            ColumnLayout {
                                Layout.fillWidth: true
                                Layout.margins: 20
                                Layout.topMargin: 8
                                spacing: 0

                                // -- extras
                                ColumnLayout {
                                    visible: gamePage.tab === "extras"
                                    Layout.fillWidth: true
                                    spacing: 0
                                    SRow {
                                        line: false
                                        title: tr("Update"); sub: app.hasUpdate ? app.updateText : tr("None"); dot: app.hasUpdate ? "ok" : "idle"
                                        Btn { compact: true; text: tr("Choose"); accessibleName: tr("Choose the update"); onClicked: app.chooseExtra("update") }
                                        Btn { compact: true; text: tr("Remove"); accessibleName: tr("Remove the update"); tone: "danger"; visible: app.hasUpdate; onClicked: app.removeExtra("update") }
                                    }
                                    SRow {
                                        title: "DLC"; sub: app.hasDlc ? app.dlcText : tr("None"); dot: app.hasDlc ? "ok" : "idle"
                                        Btn { compact: true; text: tr("Choose"); accessibleName: tr("Choose the DLC"); onClicked: app.chooseExtra("dlc") }
                                        Btn { compact: true; text: tr("Remove"); accessibleName: tr("Remove the DLC"); tone: "danger"; visible: app.hasDlc; onClicked: app.removeExtra("dlc") }
                                    }
                                    SRow {
                                        title: tr("Mods"); sub: app.mods.length > 0 ? app.modText : tr("A Luma3DS mod: a .zip or a folder. With a mod, the game counts as untested."); dot: app.hasMod ? "ok" : "idle"
                                        Btn { compact: true; text: ".zip"; accessibleName: tr("Add a mod .zip"); onClicked: app.chooseMod("zip") }
                                        Btn { compact: true; text: tr("Folder"); accessibleName: tr("Add a mod folder"); onClicked: app.chooseMod("folder") }
                                    }
                                    // the game's mods, in the order they go on: each on or off, moved, or taken off the list
                                    Repeater {
                                        model: app.mods
                                        SRow {
                                            required property var modelData
                                            required property int index
                                            line: false
                                            title: modelData.name
                                            sub: modelData.what + (modelData.on ? "" : "  ·  " + tr("off"))
                                            Toggle { on: modelData.on; accessibleName: tr("Use this mod"); onToggled: app.toggleMod(index) }
                                            Btn { compact: true; text: "↑"; tip: tr("Move up"); accessibleName: tr("Move the mod up"); visible: index > 0; onClicked: app.moveMod(index, -1) }
                                            Btn { compact: true; text: "↓"; tip: tr("Move down"); accessibleName: tr("Move the mod down"); visible: index < app.mods.length - 1; onClicked: app.moveMod(index, 1) }
                                            Btn { compact: true; text: tr("Remove"); accessibleName: tr("Remove the mod"); tone: "danger"; onClicked: app.removeMod(index) }
                                        }
                                    }
                                    Label {
                                        visible: app.mods.length > 1
                                        Layout.fillWidth: true; Layout.topMargin: 4
                                        text: tr("Mods go on from the top down: one lower in the list wins where two change the same file.")
                                        color: pal.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                                    }
                                    Label {
                                        Layout.fillWidth: true; Layout.topMargin: 10
                                        text: tr("Drop an update, DLC or mod on the window and it lands here. What you choose is remembered for this game.")
                                        color: pal.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                                    }
                                }

                                // -- saves
                                ColumnLayout {
                                    visible: gamePage.tab === "saves"
                                    Layout.fillWidth: true
                                    spacing: 0
                                    SRow {
                                        line: false
                                        title: tr("3DS save to bring along"); sub: app.saveText; dot: app.hasSave ? "ok" : "idle"
                                        Btn { compact: true; text: tr("Choose"); accessibleName: "Choose a 3DS save to pack in"; onClicked: app.bringSave() }
                                        Btn { compact: true; text: tr("Edit"); accessibleName: tr("Edit the save"); tone: "primary"; visible: app.hasSave && !app.saveEditing; onClicked: app.editSave() }
                                        Btn { compact: true; text: tr("Use original"); accessibleName: tr("Use the save as you brought it"); visible: app.saveEditing; onClicked: app.useOriginalSave() }
                                        Btn { compact: true; text: tr("Remove"); accessibleName: "Remove the 3DS save"; tone: "danger"; visible: app.hasSave; onClicked: app.removeSave() }
                                    }
                                    Label {
                                        Layout.fillWidth: true; Layout.topMargin: 10
                                        text: app.saveEditing ? tr("You're editing the Builder's own copy: your backup folder isn't touched. A backup is made before each change.")
                                                              : tr("A save folder made by Checkpoint or JKSM on your 3DS, or an emulator's save folder. It goes into the build, and the game starts with it.")
                                        color: pal.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                                    }

                                    // the editor
                                    ColumnLayout {
                                        id: saveEditor
                                        visible: app.saveEditing
                                        Layout.fillWidth: true
                                        Layout.topMargin: 14
                                        spacing: 10
                                        Label { text: tr("Files in the save"); color: pal.text; font.pixelSize: 14; font.weight: Font.DemiBold }
                                        Flow {
                                            Layout.fillWidth: true
                                            spacing: 6
                                            Repeater {
                                                model: app.saveFiles
                                                Btn {
                                                    required property var modelData
                                                    compact: true; tone: "chip"
                                                    text: modelData.name + "  ·  " + (modelData.size >= 1024 ? Math.round(modelData.size / 1024) + " KB" : modelData.size + " B")
                                                    accessibleName: modelData.name
                                                    selected: app.saveFile === modelData.name
                                                    onClicked: app.selectSaveFile(modelData.name)
                                                }
                                            }
                                        }
                                        Row {
                                            spacing: 6
                                            Btn { compact: true; text: tr("Replace file"); accessibleName: tr("Replace this file with one from the PC"); onClicked: app.replaceSaveFile(app.saveFile) }
                                            Btn { compact: true; text: tr("Save file as"); accessibleName: tr("Save this file on the PC"); onClicked: app.exportSaveFile(app.saveFile) }
                                        }
                                        Label { text: tr("A value in the file"); color: pal.text; font.pixelSize: 14; font.weight: Font.DemiBold; Layout.topMargin: 6 }
                                        Flow {
                                            Layout.fillWidth: true
                                            spacing: 6
                                            TextField {
                                                id: offsetField
                                                width: 120; height: 32
                                                placeholderText: tr("Offset (0x1A0)")
                                                Accessible.name: tr("Offset")
                                                color: pal.text; placeholderTextColor: pal.muted
                                                background: Rectangle { radius: 8; color: pal.panel2; border.color: parent.activeFocus ? pal.accent : pal.line }
                                            }
                                            ComboBox {
                                                id: bitsBox
                                                width: 100; height: 32
                                                Accessible.name: tr("Size of the value")
                                                model: ["8-bit", "16-bit", "32-bit"]
                                                currentIndex: 1
                                            }
                                            Btn { compact: true; text: tr("Read"); accessibleName: tr("Read the value"); onClicked: app.readSaveValue(offsetField.text, [8, 16, 32][bitsBox.currentIndex]) }
                                            TextField {
                                                id: valueField
                                                width: 120; height: 32
                                                text: app.saveValue
                                                placeholderText: tr("Value")
                                                Accessible.name: tr("Value")
                                                color: pal.text; placeholderTextColor: pal.muted
                                                background: Rectangle { radius: 8; color: pal.panel2; border.color: parent.activeFocus ? pal.accent : pal.line }
                                            }
                                            Btn { compact: true; tone: "primary"; text: tr("Write"); accessibleName: tr("Write the value"); onClicked: app.writeSaveValue(offsetField.text, [8, 16, 32][bitsBox.currentIndex], valueField.text) }
                                        }
                                        Flow {
                                            Layout.fillWidth: true
                                            spacing: 6
                                            TextField {
                                                id: findField
                                                width: 220; height: 32
                                                placeholderText: tr("Find text or bytes (1F 00 A2)")
                                                Accessible.name: tr("Find in the file")
                                                color: pal.text; placeholderTextColor: pal.muted
                                                background: Rectangle { radius: 8; color: pal.panel2; border.color: parent.activeFocus ? pal.accent : pal.line }
                                                onAccepted: app.findInSave(text)
                                            }
                                            Btn { compact: true; text: tr("Find next"); onClicked: app.findInSave(findField.text) }
                                            Label { height: 32; verticalAlignment: Text.AlignVCenter; text: app.saveFound === "Not found" ? tr("Not found") : app.saveFound; color: pal.muted; font.pixelSize: 13 }
                                        }
                                        Rectangle {
                                            Layout.fillWidth: true
                                            implicitHeight: hexText.implicitHeight + 20
                                            radius: 10
                                            color: pal.logBg
                                            clip: true
                                            Label { id: hexText; x: 10; y: 10; text: app.saveHex; color: pal.logText; font.family: T.mono; font.pixelSize: 12; textFormat: Text.PlainText }
                                        }
                                        Row {
                                            spacing: 6
                                            Btn { compact: true; text: "◀"; accessibleName: tr("Previous page"); enabled: app.savePage > 0; onClicked: app.saveGoPage(app.savePage - 1) }
                                            Label { height: 32; verticalAlignment: Text.AlignVCenter; text: tr("Page") + " " + (app.savePage + 1) + " / " + app.savePages; color: pal.muted; font.pixelSize: 13 }
                                            Btn { compact: true; text: "▶"; accessibleName: tr("Next page"); enabled: app.savePage + 1 < app.savePages; onClicked: app.saveGoPage(app.savePage + 1) }
                                        }
                                        Label { text: tr("Backups"); color: pal.text; font.pixelSize: 14; font.weight: Font.DemiBold; Layout.topMargin: 6 }
                                        Flow {
                                            Layout.fillWidth: true
                                            spacing: 6
                                            ComboBox {
                                                id: backupBox
                                                width: 220; height: 32
                                                Accessible.name: tr("Backups")
                                                model: app.saveBackups
                                                enabled: app.saveBackups.length > 0
                                            }
                                            Btn { compact: true; text: tr("Restore"); accessibleName: tr("Restore this backup"); enabled: app.saveBackups.length > 0; onClicked: app.restoreSaveBackup(backupBox.currentText) }
                                            Btn { compact: true; text: tr("Export for 3DS"); accessibleName: tr("Export the save for Checkpoint on the 3DS"); onClicked: app.exportSave() }
                                        }
                                        Label {
                                            Layout.fillWidth: true
                                            text: tr("A 3DS game keeps its numbers little-endian. Change one thing at a time and test it: a wrong value can make the game start a new save.")
                                            color: pal.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                                        }
                                    }
                                }

                                // -- look and sound
                                ColumnLayout {
                                    visible: gamePage.tab === "look"
                                    Layout.fillWidth: true
                                    spacing: 0
                                    RowLayout {
                                        Layout.fillWidth: true; Layout.bottomMargin: 8
                                        spacing: 6
                                        Label { text: tr("Start-up screens"); color: pal.text; font.pixelSize: 14; font.weight: Font.DemiBold; Layout.rightMargin: 6 }
                                        Btn { compact: true; tone: "chip"; text: "Virtual Console"; accessibleName: "As the Virtual Console shows a game"; selected: app.artStyle === "console"; role: Accessible.RadioButton; onClicked: app.setArtStyle("console") }
                                        Btn { compact: true; tone: "chip"; text: tr("Art only"); accessibleName: "Art on its own"; selected: app.artStyle === "picture"; role: Accessible.RadioButton; onClicked: app.setArtStyle("picture") }
                                        Item { Layout.fillWidth: true }
                                    }
                                    RowLayout {
                                        Layout.fillWidth: true; Layout.bottomMargin: 6
                                        spacing: 14
                                        ColumnLayout {
                                            spacing: 4
                                            RoundImage { Layout.preferredWidth: 192; Layout.preferredHeight: 108; radius: 10; source: app.hasArt ? app.artUrl : ""; fallback: tr("The game's own icon") }
                                            Label { text: tr("TV start-up"); color: pal.muted; font.pixelSize: 12 }
                                        }
                                        ColumnLayout {
                                            spacing: 4
                                            RoundImage { Layout.preferredWidth: 108; Layout.preferredHeight: 108; radius: 10; source: app.tileUrl || app.icon; fallback: app.gameName }
                                            Label { text: tr("Wii U Menu icon"); color: pal.muted; font.pixelSize: 12 }
                                        }
                                        Item { Layout.fillWidth: true }
                                    }
                                    // other art to choose from: SteamGridDB's banners, GameTDB's cover, the title screen
                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        Layout.bottomMargin: 8
                                        spacing: 6
                                        visible: app.coverState !== ""
                                        Label {
                                            Layout.fillWidth: true
                                            text: app.coverState === "looking" ? tr("Looking for pictures...")
                                                : app.coverState === "badkey" ? tr("SteamGridDB turned the key down. Check it under Settings.")
                                                : app.coverState === "failed" || app.coverChoices.length === 0 ? tr("No pictures found. With a SteamGridDB key (Settings) there are more.")
                                                : tr("Click one to use it as the start-up art.")
                                            color: pal.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                                        }
                                        Flow {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            Repeater {
                                                model: app.coverChoices
                                                Item {
                                                    required property var modelData
                                                    width: 176; height: 112
                                                    RoundImage { anchors.fill: parent; anchors.margins: 3; radius: 8; source: modelData.url; fallback: modelData.source }
                                                    Rectangle { anchors.fill: parent; radius: 11; color: "transparent"; border.color: app.artUrl === modelData.url ? pal.accent : pal.line; border.width: app.artUrl === modelData.url ? 3 : 1 }
                                                    Badge { x: 8; y: parent.height - height - 8; text: modelData.source; tone: "info" }
                                                    Hit { name: tr("Use this picture") + ": " + modelData.source; ringRadius: 11; onActivated: app.pickCover(modelData.path) }
                                                }
                                            }
                                        }
                                    }
                                    SRow {
                                        title: tr("Start-up art"); sub: tr(app.artText); dot: app.hasArt ? "ok" : "idle"
                                        Btn { compact: true; text: tr("More choices"); accessibleName: tr("Show more pictures to choose from"); enabled: app.coverState !== "looking"; onClicked: app.findCoverChoices() }
                                        Btn { compact: true; text: tr("Choose"); accessibleName: tr("Choose start-up art"); onClicked: app.chooseArt() }
                                        Btn { compact: true; text: tr("Default"); accessibleName: tr("Restore the default art"); visible: app.artOwn; onClicked: app.findArt() }
                                        Btn { compact: true; text: tr("Remove"); accessibleName: tr("Remove the art and icon"); tone: "danger"; visible: app.hasArt; onClicked: app.removeArt() }
                                    }
                                    SRow {
                                        title: tr("Wii U Menu icon"); sub: tr(app.iconText); dot: app.hasIconArt ? "ok" : "idle"
                                        Btn { compact: true; text: tr("Choose"); accessibleName: tr("Choose a Wii U Menu icon"); onClicked: app.chooseIcon() }
                                        Btn { compact: true; text: tr("Remove"); accessibleName: tr("Remove the icon picture"); tone: "danger"; visible: app.hasIconArt; onClicked: app.removeIcon() }
                                    }
                                    SRow {
                                        title: tr("GamePad start-up"); sub: tr(app.padArtText); dot: app.hasPadArt ? "ok" : "idle"
                                        Btn { compact: true; text: tr("Choose"); accessibleName: tr("Choose a GamePad start-up picture"); onClicked: app.choosePadArt() }
                                        Btn { compact: true; text: tr("Remove"); accessibleName: tr("Remove the GamePad picture"); tone: "danger"; visible: app.hasPadArt; onClicked: app.removePadArt() }
                                    }
                                    SRow {
                                        title: tr("GamePad bezel")
                                        sub: tr(app.bezelText) + (app.hasBezel ? "" : app.autoBezel ? " · " + tr("made from its art when it's built") : " · " + tr("black beside the screens"))
                                        dot: app.hasBezel || app.autoBezel ? "ok" : "idle"
                                        RoundImage { visible: app.hasBezel && app.bezelUrl.length > 0; width: 96; height: 54; radius: 8; source: app.bezelUrl; fallback: "" }
                                        Btn { compact: true; text: tr("From game art"); accessibleName: tr("Make a bezel from the game's art"); tip: tr("The game's art beside the GamePad's screens, in place of black"); onClicked: app.artBezel() }
                                        Btn { compact: true; text: tr("Choose"); accessibleName: tr("Choose a GamePad bezel"); onClicked: app.chooseBezel() }
                                        Btn { compact: true; text: tr("Remove"); accessibleName: tr("Remove the bezel"); tone: "danger"; visible: app.hasBezel; onClicked: app.removeBezel() }
                                    }
                                    Label { text: tr("Sound"); color: pal.text; font.pixelSize: 14; font.weight: Font.DemiBold; Layout.topMargin: 18; Layout.bottomMargin: 4 }
                                    SRow {
                                        title: tr("This game's start-up sound")
                                        sub: app.hasGameSound ? tr("Its own sound, for this game only") : app.soundSet ? tr("Your default sound (Settings)") : tr("None: the game starts silently")
                                        dot: app.hasGameSound ? "ok" : "idle"
                                        Btn { compact: true; text: "▶"; accessibleName: tr("Play this game's sound"); visible: app.hasGameSound; onClicked: app.previewSound("game") }
                                        Btn { compact: true; text: tr("Game's jingle"); accessibleName: tr("Use the game's own HOME Menu jingle"); tip: tr("The short tune the 3DS plays when the game's banner opens"); onClicked: app.useGameJingle() }
                                        Btn { compact: true; text: tr("Choose WAV"); accessibleName: tr("Choose this game's start-up sound"); onClicked: app.chooseGameSound() }
                                        Btn { compact: true; text: tr("Remove"); accessibleName: tr("Remove the game's sound"); tone: "danger"; visible: app.hasGameSound; onClicked: app.removeGameSound() }
                                    }
                                    SRow {
                                        title: tr("Default start-up sound")
                                        sub: app.soundSet ? tr("Plays for every game without a sound of its own") : tr("None set")
                                        dot: app.soundSet ? "ok" : "idle"
                                        Btn { compact: true; text: "▶"; accessibleName: tr("Play the default sound"); visible: app.soundSet; onClicked: app.previewSound("default") }
                                        Btn { compact: true; text: tr("Choose WAV"); accessibleName: "Choose the start-up sound"; onClicked: app.chooseSound() }
                                        Btn { compact: true; text: tr("Remove"); accessibleName: "Remove the start-up sound"; tone: "danger"; visible: app.soundSet; onClicked: app.removeSound() }
                                    }
                                    Label {
                                        Layout.fillWidth: true; Layout.topMargin: 10
                                        text: tr("A WAV file becomes the Wii U's .btsnd when you choose it.")
                                        color: pal.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                                    }
                                }

                                // -- output formats
                                ColumnLayout {
                                    visible: gamePage.tab === "output"
                                    Layout.fillWidth: true
                                    spacing: 8
                                    SRow {
                                        visible: !app.homeMenu && (app.outputFormat === "wup" || (app.outputFormat === "homebrew" && app.homebrewParts === "full"))
                                        title: tr("Save states")
                                        sub: tr("Add Save State and Load State to the in-game menu.")
                                        CheckBox {
                                            checked: app.saveStates
                                            enabled: !app.building
                                            onToggled: app.setSaveStates(checked)
                                        }
                                    }
                                    SRow {
                                        visible: app.outputFormat !== "launcher-shaders" && (app.outputFormat !== "homebrew" || app.homebrewParts !== "shaders")
                                        title: tr("Shader compilation")
                                        sub: tr("The PC precompiles known shaders. The Wii U can compile supported shaders missing from the build.")
                                        CheckBox {
                                            text: tr("Compile missing shaders on Wii U")
                                            checked: app.compileShaderMisses
                                            enabled: !app.building
                                            onToggled: app.setCompileShaderMisses(checked)
                                        }
                                    }
                                    SRow {
                                        visible: app.hasGame
                                        title: tr("Wii U shader report")
                                        sub: app.shaderReport || tr("Import a capture from a slow scene")
                                        Btn { compact: true; text: tr("Choose"); accessibleName: "Choose Wii U shader report"; enabled: !app.building; onClicked: app.chooseShaderReport() }
                                        Btn { compact: true; tone: "ghost"; text: tr("Clear"); accessibleName: "Clear Wii U shader report"; visible: app.shaderReport !== ""; enabled: !app.building; onClicked: app.clearShaderReport() }
                                    }
                                    SRow {
                                        visible: app.outputFormat === "wup-update"
                                        title: tr("WUP update contents")
                                        ComboBox {
                                            model: [tr("Binary only"), tr("WUP update + SD shaders"), tr("Binary + shaders")]
                                            currentIndex: ["binary", "binary-sd", "both"].indexOf(app.wupUpdateParts)
                                            onActivated: index => app.setWupUpdateParts(["binary", "binary-sd", "both"][index])
                                        }
                                    }
                                    SRow {
                                        visible: app.outputFormat === "wup" || app.outputFormat === "wup-update"
                                        title: app.outputFormat === "wup-update" ? tr("Update version") : tr("Base version")
                                        SpinBox {
                                            editable: true; from: app.outputFormat === "wup-update" ? 1 : 0; to: 65535
                                            value: app.outputFormat === "wup-update" ? app.wupUpdateVersion : app.wupBaseVersion
                                            onValueModified: app.outputFormat === "wup-update" ? app.setWupUpdateVersion(value) : app.setWupBaseVersion(value)
                                        }
                                    }
                                    SRow {
                                        visible: app.outputFormat === "homebrew"
                                        title: tr("Homebrew contents")
                                        ComboBox {
                                            property var keys: ["full", "binary", "shaders", "both"]
                                            model: [tr("Full game"), tr("Binary only"), tr("Shaders only"), tr("Binary + shaders")]
                                            currentIndex: keys.indexOf(app.homebrewParts)
                                            onActivated: index => app.setHomebrewParts(keys[index])
                                        }
                                    }
                                }

                                // -- advanced
                                ColumnLayout {
                                    visible: gamePage.tab === "adv"
                                    Layout.fillWidth: true
                                    spacing: 0
                                    SRow {
                                        line: false
                                        title: tr("Game language"); sub: tr("Used when the game supports it")
                                        ComboBox {
                                            width: 200
                                            Accessible.name: "Game language"
                                            model: app.gameLanguages
                                            currentIndex: app.gameLanguage ? app.gameLanguages.indexOf(app.gameLanguage) : 0
                                            onActivated: app.setGameLanguage(currentText)
                                        }
                                    }
                                    SRow {
                                        title: tr("Remembered for this game"); sub: tr("Its update, DLC, mod and language come back when you open it again.")
                                        Btn { compact: true; text: tr("Forget"); accessibleName: tr("Forget what's remembered for this game"); onClicked: app.resetGameOptions() }
                                    }
                                    SRow {
                                        title: tr("In-game menu"); sub: app.gameMenu ? tr("On, for every game you build. Its shortcut is under Settings.") : tr("Off: left out of the games you build.")
                                        Btn { compact: true; text: tr("Settings"); onClicked: win.page = "settings" }
                                    }
                                }
                            }
                        }
                    }
                    // what this build will be, and the buttons
                }
            }

            // ---------------- builds: the one running, the queue, and the history
            Page {
                id: buildsPage
                anchors.fill: parent
                visible: win.page === "builds"
                Header { title: tr("Builds") }
                Panel {
                    visible: app.view !== "form" || app.building
                    title: app.view === "failed" ? tr("The build stopped") : app.view === "done" ? tr("Ready to install!") : tr("Building now")
                    sub: app.view === "building" ? app.buildName : app.resultText
                    RowLayout {
                        visible: app.stages.length > 0 && app.view !== "done"
                        Layout.fillWidth: true
                        spacing: 6
                        Repeater {
                            model: app.stages
                            ColumnLayout {
                                required property var modelData
                                required property int index
                                Layout.fillWidth: true
                                Layout.preferredWidth: 1
                                spacing: 6
                                Rectangle {
                                    Layout.fillWidth: true; implicitHeight: 6; radius: 3
                                    color: index < app.stage ? pal.accent : index === app.stage ? (app.failed ? pal.red : pal.accentText) : pal.line
                                    SequentialAnimation on opacity {
                                        running: index === app.stage && app.building
                                        loops: Animation.Infinite
                                        onRunningChanged: if (!running) parent.opacity = 1
                                        NumberAnimation { to: 0.4; duration: 600 }
                                        NumberAnimation { to: 1; duration: 600 }
                                    }
                                }
                                Label { text: tr(modelData); color: index <= app.stage ? pal.text : pal.muted; font.pixelSize: 12; font.weight: Font.DemiBold; elide: Text.ElideRight; Layout.fillWidth: true }
                            }
                        }
                    }
                    RowLayout {
                        visible: app.view === "building"
                        Layout.fillWidth: true
                        spacing: 10
                        Bar { Layout.fillWidth: true; value: app.progress }
                        Label { text: Math.round(app.progress * 100) + "%"; color: pal.text; font.pixelSize: 13 }
                    }
                    Label { visible: app.view === "building"; text: app.detail; color: pal.muted; font.pixelSize: 12; elide: Text.ElideRight; Layout.fillWidth: true }
                    Label {
                        visible: app.view === "building" && app.notify
                        text: tr("Builder can notify you when the build finishes.")
                        color: pal.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; Layout.fillWidth: true
                    }
                    Flow {
                        Layout.fillWidth: true
                        spacing: 8
                        Btn { text: win.showLog ? tr("Hide details") : tr("Details"); visible: app.view !== "done"; onClicked: win.showLog = !win.showLog }
                        Btn { text: tr("Cancel"); tone: "danger"; visible: app.view === "building" && !app.queueRunning; enabled: app.building; onClicked: app.cancel() }
                        Btn { text: tr("Open folder"); tone: "primary"; visible: app.view === "done"; enabled: !win.busy; onClicked: app.openFolder() }
                        Btn { text: tr("Build another"); visible: app.view === "done"; enabled: !win.busy; onClicked: { app.back(); win.page = "games" } }
                        Btn { text: tr("Back"); visible: app.view === "failed"; enabled: !win.busy; onClicked: { app.back(); win.page = "game" } }
                    }
                    LogPanel { visible: win.showLog && app.view !== "done" }
                }
                Panel {
                    visible: app.view === "form" && !app.building
                    title: tr("No build running")
                    sub: tr("Open a game and press Build It!, or build one again from Your games.")
                    Btn { text: tr("Your games"); onClicked: win.page = "games" }
                }
                Panel {
                    visible: app.queueItems.length > 0
                    title: tr("Queue")
                    sub: tr("Each game builds with the options it had when you added it.")
                    Repeater {
                        model: app.queueItems
                        SRow {
                            required property var modelData
                            required property int index
                            title: modelData.name
                            sub: tr(modelData.status) + (modelData.detail ? " · " + modelData.detail : "")
                            dot: modelData.status === "Done" || modelData.status === "Building" || modelData.status === "Uploading" ? "ok" : modelData.status === "Failed" ? "bad" : "idle"
                            Btn {
                                compact: true; text: tr("Remove"); tone: "danger"
                                accessibleName: "Remove " + modelData.name + " from the queue"
                                visible: modelData.status === "Queued" || modelData.status === "Ready to send"
                                enabled: !win.busy
                                onClicked: app.removeQueued(index)
                            }
                        }
                    }
                    Row {
                        spacing: 8
                        Btn {
                            text: app.queueRunning ? tr("Stop queue") : tr("Run queue")
                            tone: app.queueRunning ? "danger" : "primary"
                            enabled: app.queueRunning || (!win.busy && app.queuePending > 0)
                            onClicked: app.queueRunning ? app.cancel() : app.startQueue()
                        }
                        Btn { text: tr("Clear queue"); enabled: !win.busy; onClicked: app.clearQueue() }
                    }
                }
                Panel {
                    title: tr("History")
                    sub: app.history.length ? "" : tr("Builds that finished show up here.")
                    Repeater {
                        model: app.history
                        SRow {
                            required property var modelData
                            required property int index
                            title: modelData.name
                            sub: (modelData.ok ? tr("Done") : tr("Failed")) + " · " + modelData.when + (modelData.duration ? " · " + modelData.duration : "")
                                 + (modelData.dest ? " · " + modelData.dest : "") + (modelData.ok ? "" : "\n" + modelData.detail)
                            dot: modelData.ok ? "ok" : "bad"
                            Btn { compact: true; text: tr("Open folder"); visible: modelData.ok; onClicked: app.openHistoryFolder(index) }
                            Btn { compact: true; text: tr("Details"); onClicked: app.showHistoryDetails(index) }
                            Btn { compact: true; text: tr("Report a problem"); tone: "ghost"; visible: !modelData.ok; onClicked: app.reportProblem(index) }
                            Btn { compact: true; text: tr("Retry packing"); visible: modelData.canRetryPack; enabled: !win.busy; onClicked: app.retryPacking(index) }
                            Btn { compact: true; text: tr("Build again"); accessibleName: tr("Build again") + ": " + modelData.name; enabled: !win.busy && !win.missingFiles; onClicked: app.rebuildGame(modelData.path) }
                        }
                    }
                    Btn { visible: app.history.length > 0; compact: true; tone: "ghost"; text: tr("Clear history"); enabled: !win.busy; onClicked: app.clearHistory() }
                }
            }

            // ---------------- the compatibility list
            Page {
                id: compatPage
                objectName: "compatPage"  // test_window.py filters it
                anchors.fill: parent
                visible: win.page === "compat"
                property string platformFilter: "all"
                property string query: ""
                onPlatformFilterChanged: contentY = 0
                Header {
                    title: tr("Compatibility")
                    sub: tr("Playtests on a Wii U and in Cemu. Limited checks cover start-up or setup scenes. With a mod, every game counts as untested.")
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: 8
                    TextField {
                        width: 220; height: 36
                        placeholderText: tr("Search")
                        Accessible.name: tr("Search the list")
                        color: pal.text; placeholderTextColor: pal.muted
                        background: Rectangle { radius: 9; color: pal.panel; border.color: parent.activeFocus ? pal.accent : pal.line }
                        onTextChanged: compatPage.query = text
                    }
                    Btn { compact: true; tone: "chip"; text: tr("All platforms"); accessibleName: "Show all platforms"; selected: compatPage.platformFilter === "all"; onClicked: compatPage.platformFilter = "all" }
                    Btn { compact: true; tone: "chip"; text: tr("Plays on Wii U"); accessibleName: "Show games playtested on Wii U"; selected: compatPage.platformFilter === "wiiu"; onClicked: compatPage.platformFilter = "wiiu" }
                    Btn { compact: true; tone: "chip"; text: tr("Plays in Cemu"); accessibleName: "Show games playtested in Cemu"; selected: compatPage.platformFilter === "cemu"; onClicked: compatPage.platformFilter = "cemu" }
                }
                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: 44
                    radius: 12
                    color: pal.panel
                    border.color: pal.line
                    Rectangle { x: 14; width: 8; height: 8; radius: 4; anchors.verticalCenter: parent.verticalCenter; color: app.compatState === "failed" ? pal.red : app.compatFetched ? pal.okDot : pal.track }
                    Label {
                        x: 30; width: parent.width - 30 - refreshBtn.width - 24
                        anchors.verticalCenter: parent.verticalCenter
                        elide: Text.ElideRight
                        color: pal.text; font.pixelSize: 13
                        text: app.compatState === "checking" ? tr("Looking on GitHub...")
                            : app.compatState === "failed" ? tr("GitHub couldn't be reached. This is the list this Builder came with.")
                            : app.compatFetched ? tr("Updated from GitHub") + " " + app.compatFetched
                            : tr("The list this Builder came with. New playtests come from GitHub without a new app.")
                    }
                    Btn { id: refreshBtn; compact: true; anchors.right: parent.right; anchors.rightMargin: 8; anchors.verticalCenter: parent.verticalCenter; text: tr("Check now"); accessibleName: tr("Check GitHub for a newer list"); enabled: app.compatState !== "checking"; onClicked: app.refreshCompat() }
                }
                Panel {
                    padding: 0
                    Repeater {
                        model: app.compatList.filter(g => {
                            if (compatPage.query && g.name.toLowerCase().indexOf(compatPage.query.toLowerCase()) < 0) return false;
                            if (compatPage.platformFilter === "wiiu") return g.wiiu_status === "Complete" || g.wiiu_status === "Plays";
                            if (compatPage.platformFilter === "cemu") return g.cemu_status === "Plays";
                            return true;
                        })
                        Item {
                            id: cRow
                            required property var modelData
                            required property int index
                            objectName: "compatibilityRow"
                            Layout.fillWidth: true
                            implicitHeight: rowCol.implicitHeight + 24
                            Rectangle { visible: cRow.index > 0; width: parent.width; height: 1; color: pal.line }
                            ColumnLayout {
                                id: rowCol
                                x: 20; y: 12; width: parent.width - 40 - badges.width - 12
                                spacing: 3
                                Label { text: cRow.modelData.name; color: pal.text; font.pixelSize: 14; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                                Repeater {
                                    model: [
                                        { platform: "Wii U", filter: "wiiu", note: cRow.modelData.wiiu_note },
                                        { platform: "Cemu", filter: "cemu", note: cRow.modelData.cemu_note }
                                    ]
                                    Label {
                                        required property var modelData
                                        Layout.fillWidth: true
                                        text: modelData.platform + " · " + modelData.note
                                        color: pal.muted; font.pixelSize: 13; wrapMode: Text.WordWrap
                                        visible: modelData.note.length > 0 && (compatPage.platformFilter === "all" || compatPage.platformFilter === modelData.filter)
                                    }
                                }
                            }
                            Column {
                                id: badges
                                anchors.right: parent.right; anchors.rightMargin: 20; y: 12
                                spacing: 6
                                Badge { text: "Wii U: " + stTr(cRow.modelData.wiiu_status); tone: statusTone(cRow.modelData.wiiu_status); anchors.right: parent.right }
                                Badge { text: "Cemu: " + stTr(cRow.modelData.cemu_status); tone: statusTone(cRow.modelData.cemu_status); anchors.right: parent.right }
                            }
                        }
                    }
                }
            }

            // ---------------- settings
            Page {
                id: settingsPage
                anchors.fill: parent
                visible: win.page === "settings"
                Header { title: tr("Settings") }
                UpdateCard { }
                Panel {
                    title: tr("Shared shader library")
                    SRow {
                        title: tr("Storage on the Wii U")
                        sub: tr("The Wii U keeps this setting in its internal storage.")
                        ComboBox {
                            property var keys: ["nand", "usb", "sd"]
                            model: [tr("Internal storage (NAND)"), tr("USB storage"), tr("SD card")]
                            currentIndex: keys.indexOf(app.launcherShaderStorage)
                            enabled: !win.busy
                            onActivated: index => app.setLauncherShaderStorage(keys[index])
                        }
                    }
                }
                Panel {
                    title: tr("Your files")
                    sub: tr("They stay on this PC. The Builder never shows or keeps keys.")
                    enabled: !win.busy
                    SRow {
                        title: tr("3DS keys"); sub: tr(app.keysText); dot: app.keysOk ? "ok" : app.keysNeeded ? "bad" : "idle"; mono: app.keysOk
                        Btn { compact: true; tone: "ghost"; text: tr("What is this?"); accessibleName: "Info: 3DS keys"; onClicked: app.explain("keys") }
                        Btn { compact: true; text: tr("Folder"); accessibleName: "Choose the 3DS keys folder"; onClicked: app.chooseKeys() }
                    }
                    SRow {
                        title: "Wii U otp.bin"; sub: tr(app.otpText); dot: app.otpOk ? "ok" : "bad"; mono: app.otpOk
                        Btn { compact: true; tone: "ghost"; text: tr("What is this?"); accessibleName: "Info: otp.bin"; onClicked: app.explain("otp") }
                        Btn { compact: true; text: tr("File"); accessibleName: "Choose otp.bin"; onClicked: app.chooseOtp() }
                    }
                    SRow {
                        title: tr("3DS system files"); sub: tr(app.sysText); dot: app.sysOk ? "ok" : "bad"
                        Btn { compact: true; tone: "ghost"; text: tr("What is this?"); accessibleName: "Info: 3DS system files"; onClicked: app.explain("system") }
                        Btn { compact: true; text: tr("Folder"); accessibleName: "Choose the 3DS system files folder"; onClicked: app.chooseSystem() }
                    }
                }
                GridLayout {
                    Layout.fillWidth: true
                    columns: win.narrow ? 1 : 2
                    columnSpacing: 18
                    rowSpacing: 18
                    Panel {
                        Layout.alignment: Qt.AlignTop
                        title: tr("Language")
                        sub: tr("Follows Windows unless you choose one. Texts without a translation stay English.")
                        Flow {
                            Layout.fillWidth: true
                            spacing: 6
                            Btn {
                                compact: true; tone: "chip"; role: Accessible.RadioButton
                                text: tr("System") + " (" + (app.uiLanguages.find(l => l.code === app.systemLanguage) || { name: "English" }).name + ")"
                                accessibleName: "Follow Windows' language"
                                selected: app.uiLanguage === "system"
                                onClicked: app.setLanguage("system")
                            }
                            Repeater {
                                model: app.uiLanguages
                                Btn {
                                    required property var modelData
                                    compact: true; tone: "chip"; role: Accessible.RadioButton
                                    text: modelData.name
                                    selected: app.uiLanguage === modelData.code
                                    onClicked: app.setLanguage(modelData.code)
                                }
                            }
                        }
                    }
                    Panel {
                        Layout.alignment: Qt.AlignTop
                        title: tr("Graphics")
                        sub: tr("If the window stays white or flickers on a PC, another way of drawing helps. A window that draws nothing starts again in the next way by itself.")
                        Flow {
                            Layout.fillWidth: true
                            spacing: 6
                            Btn { compact: true; tone: "chip"; role: Accessible.RadioButton; text: tr("Automatic"); accessibleName: tr("Draw with Direct3D"); selected: (app.graphicsPending || app.graphicsMode) === "auto"; onClicked: app.setGraphics("auto") }
                            Btn { compact: true; tone: "chip"; role: Accessible.RadioButton; text: "OpenGL"; accessibleName: tr("Draw with OpenGL"); selected: (app.graphicsPending || app.graphicsMode) === "opengl"; onClicked: app.setGraphics("opengl") }
                            Btn { compact: true; tone: "chip"; role: Accessible.RadioButton; text: tr("Safe"); accessibleName: tr("Draw without the graphics card's help"); selected: (app.graphicsPending || app.graphicsMode) === "software"; onClicked: app.setGraphics("software") }
                        }
                        Label {
                            Layout.fillWidth: true
                            visible: app.graphicsPending.length > 0
                            text: tr("Takes effect when the Builder starts again.")
                            color: pal.accentText; font.pixelSize: 12; font.weight: Font.Bold; wrapMode: Text.WordWrap
                        }
                        SRow {
                            title: tr("Light effects"); sub: tr("No blur, shadows or drifting colour: easier on a slow or troublesome graphics card")
                            Toggle { on: app.liteGraphics; accessibleName: tr("Light effects"); enabled: app.graphicsMode !== "software"; onToggled: (on) => app.setLite(on) }
                        }
                        Row {
                            spacing: 8
                            Btn { compact: true; text: tr("Restart now"); accessibleName: tr("Start the Builder again"); visible: app.graphicsPending.length > 0; enabled: !win.busy; onClicked: app.restartApp() }
                            Btn { compact: true; text: tr("Open the log"); accessibleName: tr("Show window.log, to send with a report"); onClicked: app.openLog() }
                        }
                    }
                    Panel {
                        Layout.alignment: Qt.AlignTop
                        title: tr("Sound")
                        sub: tr("A click for what you press, and calm music behind the window. Both are made by the Builder itself.")
                        SRow {
                            line: false
                            title: tr("Clicks and chimes")
                            Toggle { on: app.soundFx; accessibleName: tr("Clicks and chimes"); onToggled: (on) => app.setSoundFx(on) }
                        }
                        Slider {
                            Layout.fillWidth: true
                            visible: app.soundFx
                            from: 0; to: 100; stepSize: 5
                            value: app.fxVolume
                            Accessible.name: tr("Volume of the clicks")
                            onMoved: app.setFxVolume(value)
                        }
                        SRow {
                            title: tr("Background music")
                            Toggle { on: app.soundMusic; accessibleName: tr("Background music"); onToggled: (on) => app.setSoundMusic(on) }
                        }
                        Slider {
                            Layout.fillWidth: true
                            visible: app.soundMusic
                            from: 0; to: 100; stepSize: 5
                            value: app.musicVolume
                            Accessible.name: tr("Volume of the music")
                            onMoved: app.setMusicVolume(value)
                        }
                    }
                    Panel {
                        Layout.alignment: Qt.AlignTop
                        title: tr("Appearance")
                        Flow {
                            Layout.fillWidth: true
                            spacing: 6
                            Btn { compact: true; tone: "chip"; role: Accessible.RadioButton; text: tr("System"); accessibleName: "System theme"; selected: app.themeMode === "system"; onClicked: app.setThemeMode("system") }
                            Btn { compact: true; tone: "chip"; role: Accessible.RadioButton; text: tr("Light"); accessibleName: "Light theme"; selected: app.themeMode === "light"; onClicked: app.setThemeMode("light") }
                            Btn { compact: true; tone: "chip"; role: Accessible.RadioButton; text: tr("Dark"); accessibleName: "Dark theme"; selected: app.themeMode === "dark"; onClicked: app.setThemeMode("dark") }
                        }
                        SRow {
                            title: tr("Notify me when a build ends"); sub: tr("A Windows notification, when the window isn't in front")
                            Toggle { on: app.notify; accessibleName: tr("Notify me when a build ends"); onToggled: (on) => app.setNotify(on) }
                        }
                        SRow {
                            title: tr("Simple window"); sub: tr("A plain window with tabs and buttons")
                            Btn { compact: true; text: tr("Switch"); accessibleName: "Switch to the simple window"; enabled: !app.building; onClicked: app.setLayout("simple") }
                        }
                    }
                    Panel {
                        Layout.alignment: Qt.AlignTop
                        title: tr("Art and sound")
                        SRow {
                            line: false
                            title: tr("Banners and icons")
                            sub: app.artKeySet ? tr("From SteamGridDB, with your key. GameTDB's covers fill in where it has nothing.")
                                               : tr("Covers from GameTDB. With a free SteamGridDB key (steamgriddb.com, Preferences, API) each game gets a wide banner.")
                            Btn { compact: true; text: app.artKeySet ? tr("Key") : tr("Add key"); accessibleName: "SteamGridDB key"; onClicked: app.setArtKey() }
                        }
                        SRow {
                            title: tr("Game art beside the GamePad's screens")
                            sub: tr("Every game without a bezel of its own gets one made from its art, in place of black")
                            Toggle { on: app.autoBezel; accessibleName: tr("Game art beside the GamePad's screens"); onToggled: (on) => app.setAutoBezel(on) }
                        }
                        SRow {
                            title: tr("Default start-up sound")
                            sub: app.soundSet ? tr("Plays while a game starts") : tr("None: games start silently")
                            dot: app.soundSet ? "ok" : "idle"
                            Btn { compact: true; text: tr("Choose WAV"); accessibleName: "Choose the default start-up sound"; onClicked: app.chooseSound() }
                            Btn { compact: true; text: tr("Remove"); accessibleName: "Remove the default start-up sound"; tone: "danger"; visible: app.soundSet; onClicked: app.removeSound() }
                        }
                    }
                    Panel {
                        Layout.alignment: Qt.AlignTop
                        title: tr("In-game menu")
                        SRow {
                            line: false
                            title: tr("Overlay on the TV and GamePad"); sub: app.gameMenu ? tr("In the games you build") : tr("Left out of the games you build")
                            Toggle { on: app.gameMenu; accessibleName: "In-game menu"; onToggled: (on) => app.setGameMenu(on) }
                        }
                        SRow {
                            visible: app.gameMenu
                            enabled: !win.busy
                            title: tr("Shortcut")
                            sub: app.menuShortcut ? tr("Press both buttons together. Applies to new builds.") : tr("Default: click the left stick.")
                        }
                        OverlayShortcut { visible: app.gameMenu; enabled: !win.busy; builder: app }
                        SRow {
                            title: tr("Menu style"); visible: app.gameMenu
                            sub: app.menuStyle === "vc" ? tr("Virtual Console: the Wii U's DS Virtual Console menu, from your own copy")
                                 : app.menuStyle === "classic" ? tr("Classic") : tr("New")
                            Btn { compact: true; text: tr("New"); onClicked: app.setMenuStyle("new") }
                            Btn { compact: true; text: tr("Classic"); onClicked: app.setMenuStyle("classic") }
                            Btn { compact: true; text: tr("Virtual Console"); onClicked: app.setMenuStyle("vc") }
                        }
                        SRow {
                            title: tr("DS Virtual Console game"); visible: app.gameMenu && app.menuStyle === "vc"
                            sub: app.vcMenuText
                            dot: app.vcMenuReady ? "ok" : "bad"
                            Btn { compact: true; text: tr("Folder"); enabled: !win.busy; accessibleName: "Choose a DS Virtual Console game's content folder"; onClicked: app.chooseVcMenu() }
                        }
                        Image {  // what the menu looks like, drawn from the player's own copy (vcmenu.preview)
                            visible: app.gameMenu && app.menuStyle === "vc" && app.vcMenuPreview !== ""
                            source: app.vcMenuPreview
                            Layout.fillWidth: true
                            Layout.maximumWidth: 480
                            Layout.preferredHeight: width * 9 / 16
                            fillMode: Image.PreserveAspectFit
                            smooth: true; mipmap: true; asynchronous: true; cache: false
                            Accessible.name: "What the Virtual Console menu looks like"
                        }
                        SRow {
                            title: tr("Online Play")
                            Btn { compact: true; text: tr("Set up SD card"); enabled: !win.busy; onClicked: app.configureOnline() }
                        }
                    }
                    Panel {
                        Layout.alignment: Qt.AlignTop
                        title: tr("Wii U on the network")
                        sub: tr("Games can go straight to the Wii U's SD card. On the Wii U: Aroma with the ftpiiu plugin on (L + D-Pad Down + Minus opens the plugin menu). Its address is shown there.")
                        Flow {
                            Layout.fillWidth: true
                            spacing: 6
                            TextField {
                                id: wiiuField
                                width: 170; height: 32
                                text: app.wiiuAddress
                                placeholderText: "192.168.1.23"
                                Accessible.name: tr("The Wii U's address")
                                color: pal.text; placeholderTextColor: pal.muted
                                background: Rectangle { radius: 8; color: pal.panel2; border.color: parent.activeFocus ? pal.accent : pal.line }
                                onEditingFinished: app.setWiiuAddress(text)
                            }
                            Btn { compact: true; text: tr("Test"); accessibleName: tr("Test the connection to the Wii U"); onClicked: { app.setWiiuAddress(wiiuField.text); app.testWiiu() } }
                            Btn { compact: true; text: tr("Find Wii U"); onClicked: app.findWiiu() }
                        }
                        Label { visible: app.wiiuState.length > 0; Layout.fillWidth: true; text: tr(app.wiiuState); color: pal.muted; font.pixelSize: 12; wrapMode: Text.WordWrap }
                    }
                    Panel {
                        Layout.alignment: Qt.AlignTop
                        title: tr("Storage")
                        SRow {
                            line: false
                            title: tr("Build folder"); sub: app.buildText
                            Btn { compact: true; text: tr("Folder"); accessibleName: "Choose a folder for building games"; enabled: !app.building; onClicked: app.chooseBuild() }
                            Btn { compact: true; text: tr("Default"); accessibleName: "Build in the usual folder"; visible: app.buildCustom; enabled: !app.building; onClicked: app.defaultBuild() }
                        }
                        SRow {
                            title: tr("Parallel SD builds")
                            Btn { compact: true; text: app.parallelBuilds ? tr("On") : tr("Off"); enabled: !win.busy; onClicked: app.setParallelBuilds(!app.parallelBuilds) }
                        }
                    }
                    Panel {
                        Layout.alignment: Qt.AlignTop
                        title: tr("Updates")
                        SRow {
                            id: updatesRow
                            readonly property string st: app.updateState
                            line: false
                            title: app.releaseTag ? "3DS2U " + app.version : tr("A test build")
                            sub: st === "checking" ? tr("Checking...") : st === "none" ? tr("Up to date.")
                                : st === "downloading" || st === "unpacking" ? tr("The update is downloading.")
                                : st === "ready" || st === "restarting" ? tr("The update is ready.")
                                : ["available", "failed"].indexOf(st) >= 0 ? tr("An update is out.") : ""
                            Btn { compact: true; text: tr("Check for updates"); enabled: app.updateState !== "checking"; onClicked: app.checkUpdate() }
                        }
                        Label {
                            Layout.fillWidth: true
                            visible: app.updateSetAside
                            text: tr("An update didn't start on this PC before and was set aside. Check for updates to try it again.")
                            color: pal.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                        }
                        Btn { compact: true; tone: "ghost"; text: tr("About and licences"); onClicked: app.about() }
                    }
                }
            }

            // ---------------- help
            Page {
                id: helpPage
                anchors.fill: parent
                visible: win.page === "help"
                property string query: ""
                Header {
                    title: tr("Help")
                    sub: app.faq.length ? tr("Questions and answers. Click one to open it.") : tr("No questions and answers came with this copy of the builder.")
                    TextField {
                        width: 240; height: 40
                        placeholderText: tr("Search help")
                        Accessible.name: tr("Search help")
                        color: pal.text; placeholderTextColor: pal.muted
                        background: Rectangle { radius: 9; color: pal.panel; border.color: parent.activeFocus ? pal.accent : pal.line }
                        onTextChanged: helpPage.query = text
                    }
                }
                Panel {
                    padding: 0
                    Repeater {
                        model: app.faq
                        ColumnLayout {
                            id: qa
                            required property var modelData
                            required property int index
                            readonly property bool open: win.openFaq === index
                            readonly property bool matches: !helpPage.query || (modelData.q + " " + modelData.a).toLowerCase().indexOf(helpPage.query.toLowerCase()) >= 0
                            visible: matches
                            Layout.fillWidth: true
                            spacing: 0
                            Item {
                                Layout.fillWidth: true
                                implicitHeight: Math.max(52, ql.implicitHeight + 24)
                                Rectangle { visible: qa.index > 0; width: parent.width; height: 1; color: pal.line }
                                Label { id: ql; x: 20; width: parent.width - 70; anchors.verticalCenter: parent.verticalCenter; text: qa.modelData.q; color: pal.text; font.pixelSize: 15; font.weight: Font.DemiBold; wrapMode: Text.WordWrap }
                                Label { anchors.right: parent.right; anchors.rightMargin: 20; anchors.verticalCenter: parent.verticalCenter; text: qa.open ? "−" : "+"; color: pal.muted; font.pixelSize: 20 }
                                Hit { name: qa.modelData.q; description: qa.open ? qa.modelData.a : ""; onActivated: win.openFaq = qa.open ? -1 : qa.index }
                            }
                            Label {
                                visible: qa.open
                                Layout.fillWidth: true
                                Layout.leftMargin: 20; Layout.rightMargin: 20; Layout.bottomMargin: 16
                                text: qa.modelData.a; color: pal.muted; font.pixelSize: 14; wrapMode: Text.WordWrap
                            }
                        }
                    }
                }
                Row {
                    spacing: 8
                    Btn { compact: true; tone: "ghost"; text: tr("About and licences"); accessibleName: "About and licences (Help)"; onClicked: app.about() }
                }
            }
        }

        // files dropped anywhere on the window
        DropArea {
            anchors.fill: parent
            enabled: !win.busy
            onDropped: (drop) => { app.dropFiles(drop.urls.map(u => u.toString())); if (app.hasGame && win.page !== "builds") win.page = "game" }
            Rectangle {
                anchors.fill: parent
                visible: parent.containsDrag
                color: "transparent"
                border.color: pal.accent
                border.width: 4
                Rectangle {
                    anchors.centerIn: parent
                    width: dropLab.implicitWidth + 40; height: 56; radius: 28
                    color: pal.accent
                    Label { id: dropLab; anchors.centerIn: parent; text: tr("Drop to add"); color: pal.onAccent; font.pixelSize: 16; font.weight: Font.DemiBold }
                }
            }
        }
    }

    // ---------------------------------------------------------------- a question or a message, over the dimmed window
    Item {
        id: dialogLayer
        objectName: "dialog"  // test_window.py looks for it
        anchors.fill: parent
        visible: !!app.dialog
        onDChanged: if (app.dialog) Qt.callLater(yesPill.focusIn)  // each question, not just the first, starts on yes
        readonly property var d: app.dialog || ({ title: "", message: "", yes: "OK", no: "", tone: "info" })
        Rectangle {
            anchors.fill: parent
            color: pal.dim
            MouseArea { anchors.fill: parent; hoverEnabled: true; acceptedButtons: Qt.AllButtons; onWheel: (wheel) => wheel.accepted = true }
        }
        Rectangle {
            id: ask
            width: Math.min(620, parent.width - 48)
            // never more than 80% of the window: a long message scrolls and the buttons stay in sight
            height: Math.min(parent.height * 0.8, askTitle.implicitHeight + message.implicitHeight + 120)
            anchors.centerIn: parent
            radius: 18
            color: pal.panel
            border.color: pal.line
            Rectangle {
                x: 24; y: 28; width: 10; height: 10; radius: 5
                color: dialogLayer.d.tone === "warn" || dialogLayer.d.tone === "error" ? pal.red : pal.accent
            }
            Label {
                id: askTitle
                x: 44; y: 20; width: ask.width - 68
                text: dialogLayer.d.title; color: pal.text; font.family: T.display; font.pixelSize: 20; font.weight: Font.DemiBold; wrapMode: Text.WordWrap
            }
            Flickable {
                id: msgView
                x: 24; y: askTitle.y + askTitle.height + 12; width: ask.width - 40
                height: ask.height - y - 76
                contentHeight: message.implicitHeight
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar { policy: msgView.contentHeight > msgView.height ? ScrollBar.AlwaysOn : ScrollBar.AsNeeded }
                Label { id: message; width: msgView.width - 16; text: dialogLayer.d.message; color: pal.muted; font.pixelSize: 14; wrapMode: Text.Wrap }
            }
            Row {
                anchors.right: parent.right; anchors.rightMargin: 20
                anchors.bottom: parent.bottom; anchors.bottomMargin: 18
                spacing: 8
                Btn { id: noPill; visible: dialogLayer.d.no.length > 0; text: dialogLayer.d.no; onClicked: app.answer(false) }
                Btn { id: yesPill; text: dialogLayer.d.yes; tone: "primary"; onClicked: app.answer(true) }
            }
        }
    }

    Shortcut { sequences: [StandardKey.Open]; enabled: !win.blocked && !win.busy; onActivated: { app.chooseGame(); if (app.hasGame) win.page = "game" } }
    Shortcut { sequence: "F1"; enabled: !win.blocked; onActivated: win.page = "help" }
    Shortcut { sequences: ["Return", "Enter"]; enabled: dialogLayer.visible && !noPill.hasFocus; onActivated: app.answer(true) }
    Shortcut { sequence: "Escape"; enabled: win.blocked; onActivated: app.answer(false) }
}

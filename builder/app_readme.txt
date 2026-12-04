3DS2U {version}
=========================

3DS2U turns your own 3DS game dumps into games you install on your Wii U. There's nothing else to install: this folder is the whole program.


WHAT YOU NEED

- A Windows 10 or 11 PC (64-bit). While a game builds, drive C: needs about three times the game's size free.
- Your 3DS game dump: a .3ds, .cci, .cia, .cxi or .app file, encrypted or decrypted. Its update and DLC too, if you want them in.
- For encrypted dumps: boot9.bin from your own 3DS, from GodMode9. Some encrypted titles also need their title seed in seeddb.bin. Use C:\Users\<you>\.3ds or choose your key folder in the Builder.
  - boot9.bin: open [M:] MEMORY VIRTUAL, highlight boot9.bin and press Y, then open [0:] SDCARD, press Y again and choose Copy.
  - seeddb.bin: press HOME, choose More..., then Build support files. It lands in gm9/out on the SD card.
  Each row under "Your Files" in the builder has an "Info" button with these steps, and the Help page's questions and answers have them too.
- Your Wii U's otp.bin, from your own console's NAND backup. The game is packed with it. The builder never shows the key and never stores it.
- A Wii U with Aroma and WUP Installer GX2, and its SD card.
- Your 3DS's system files: a few small files every 3DS keeps in its own memory, the system font many games write their text in, the
  parts Miis are drawn from and the list of bad words games check typed names against. Games load them from the console, so dumps don't
  have them: Mii games stop without the Mii parts, and Tomodachi Life without the word list. From your own 3DS, either way:
  - Azahar: File > Set Up System Files, with the Artic Setup Tool running on your 3DS. The builder then finds them by itself.
  - GodMode9: [1:] SYSNAND CTRNAND > title holds them in two folders, 0004009b (the font and the Mii parts) and 000400db (the word list).
    Highlight 0004009b and press Y, open [0:] SDCARD, press Y again and choose Copy (not Move); then copy 000400db the same way, next to it.
    In the builder, press "Folder" next to "3DS System Files" and choose that 0004009b folder. Copied this way the files are
    encrypted, so the builder needs your 3DS keys (boot9.bin) to read them.
  The builder also looks in Citra's user folder, and in Downloads, Desktop and Documents. It copies them once and keeps them for every game after.
- For standard 3DS Mii QR codes, put just the slot0x31KeyN line from your own 3DS key file in 3dii-u/mii_qr.key on your Wii U SD card before
  starting the game. The key stays on the card outside the install package.


GETTING STARTED

1. Unzip the whole "3DS2U" folder to a short path such as C:\Games. Keep the engine folder next to the exe, and don't run it from inside the zip.
   If Windows says a path is too long while unzipping, or the builder says files are missing, unzip it again into a shorter folder.
2. Open "3DS2U.exe". This build isn't signed, so Windows may say it "protected your PC": click "More info", then "Run anyway".
3. Click the big "+" tile (or press Ctrl+O) and choose your dump. The builder then asks about the game's update, DLC and mods.
4. Under "Your Files", each light turns cyan once the builder has that file.
5. Under "Put it on", choose your SD card or a folder, then press "Build It!".
   For several games, configure each one and press "Add to queue". Press "Run queue" to build them in order.
   Big games take a while: the game's code is recompiled for the Wii U and its shaders are compiled ahead of time.
   The first build also compiles the builder's own runtime, so it takes a few minutes longer than the rest.
6. Put the SD card in the Wii U and install the game with WUP Installer GX2.
   Keep the old game and save installed. If the new build has a different Wii U title ID, it installs separately and does not pick up the old save.
   Back up the old save and transfer it with a Wii U save manager before removing the old install.
   To update a matching 2.0 native WUP base, choose WUP update and supply the matching .base.json from that base build. Install the update on the same storage device as the base.


WHICH GAMES WORK

Open Games > Compatibility List. Choose "Plays on Wii U" for hardware playtests or "Plays in Cemu" for emulator playtests.
The notes describe the tested edition, the sections played, and any known problems.

- "Complete on Wii U" means someone finished the game on a Wii U.
- "Plays on Wii U" and "Plays in Cemu" describe gameplay on the named platform. Some games appear in both lists.
- "Limited" means an earlier stage such as startup or setup was checked.
- "Untested" means gameplay on that platform is unverified. Updates, DLC, and mods can change compatibility.
- The right stick and ZL/ZR provide Circle Pad Pro input when a game connects to that accessory. Otherwise ZL/ZR also act as L/R.


IF A GAME RUNS SLOWLY OR FREEZES ON THE WII U

- Turn off the SDCafiine and FTP (FTPiiU) plugins while you play: open Aroma's plugin menu (L + D-pad Down + Minus), switch both off, then
  start the game again. Aroma comes with FTPiiU switched on. It works on the same processor cores as the game and holds it up: games have
  slowed to a crawl and frozen with their sound looping until it was off. With SDCafiine on, a tester's New Super Mario Bros. 2 ran very
  slowly everywhere.
- The first time a game shows a new kind of scene it can stutter for a moment while the console makes that scene's shaders. It keeps them,
  so the next time is smooth.


UPDATES

- When it starts, the builder asks GitHub for the list of its releases; it only downloads the one you choose. If there's an update, the
  Build page offers it; Help > Check for updates asks again at any time.
- Press "Update" and the new version is downloaded into the builder's data folder, %LOCALAPPDATA%\3DS2U\app. It opens from then
  on: at once with "Restart now", or the next time you start the builder. The folder you unzipped is never changed.
- If an update goes wrong: hold Shift while starting the builder to open the copy you unzipped, or delete the folder
  %LOCALAPPDATA%\3DS2U\app and the copy you unzipped runs again. A version that fails to start is set aside by itself, and
  Help > Check for updates offers it again.


REPORTING A PROBLEM

- If a build fails, press "Details" and copy what it says.
- Say which game it is (title and region), and whether you added an update, DLC or a mod.
- For a game that goes wrong on the Wii U, say where in the game it happens and what you saw.


WHAT STAYS ON YOUR PC

- The builder works in %LOCALAPPDATA%\3DS2U.
  It keeps its compiled runtime there for the next game, plus up to 2 GB of each game's compiled code, so building a game again
  (with its update, or after a Builder update) only compiles what changed. It deletes each game's other work files when the build ends.
  Deleting that folder frees the space; the builder makes it again.
- The games don't use the SD card: their saves, settings and the shaders your console makes for them stay on the console.
- Your dumps are never changed. Your keys are only read.
- The games you build are made from your dumps and your keys: don't share them.

- When you pick a game, the builder downloads its cover art from GameTDB (art.gametdb.com) for the game's start-up screens.
  The default Wii U Menu icon uses that game's own icon with a Virtual Console-style frame. A custom menu icon replaces it as supplied.
  It sends only the four letters of the game's product code. The "Art" pill on the game's tile lets you choose your own picture for the start-up screens, another for the Wii U Menu icon, or remove them to use the game's icon.
  Its "GamePad bezel" line takes a picture the GamePad shows beside the screens, a bezel or overlay, in place of black: any picture, scaled to fill
  the GamePad (854x480), its edges cut where its shape differs. "GamePad start screen" gives the GamePad a start-up picture of its own,
  shown as it is (the TV's otherwise), and "This game's sound" a start-up sound for that game alone, in place of the one for all games.
- With a SteamGridDB key (Help page, "Art and sound"; the key is free, on steamgriddb.com under Preferences, API) each game gets a banner for
  its start-up screens from SteamGridDB instead. Its menu icon still uses the game's own framed icon unless you choose a custom one. The builder sends the game's name (and its names in other
  regions, if SteamGridDB doesn't know this one) and your key there, and nothing else; the key stays in the builder's settings on this PC.
- A start-up sound is yours to add (Help page, "Art and sound"): choose a WAV file and every game you build plays it while it starts.
- Choose two buttons under Overlay shortcut on the Help page, or on the Art and Sound tab in the simple window. The choice applies to new builds.
  With Default selected, click the left stick to open the in-game menu.
- The builder asks GitHub for the list of its releases, and downloads one from there only when you press "Update".

UI and art design by syntcity.
Virtual Console-style icon design by Walegy: https://github.com/J-Glitch2502/3dii-u/issues/45
Compressed-CRO and static-module startup support by Clone-34242342:
https://github.com/J-Glitch2502/3dii-u/pull/16
First-trial extraction fixes, Ocarina of Time 3D build-mode support and the Circle Pad Pro/New 3DS input foundation by creeper88-boy:
https://github.com/J-Glitch2502/3dii-u/pull/24
https://github.com/J-Glitch2502/3dii-u/pull/42
https://github.com/J-Glitch2502/3dii-u/pull/44

The builder comes with no game, no game data and no keys. This is a beta, with no warranty.
Third-party notices.txt lists the open-source software it carries.

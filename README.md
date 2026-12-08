# REX-Mods

## Global fighter lighting for vanilla REX

Built for **Project REX 0½ Hotfix 1, Wii release**, with NTSC-U Super Smash Bros. Brawl (RSBE01). Open the Code Menu with **L + R + D-pad Down** on a GameCube controller. The main page has three independent switches. All start **OFF** and apply to every player and CPU.

| Global code | Effect |
| --- | --- |
| Fighter Self-Shadows | Moving parts of a fighter cast shadows on its own body. |
| Fighter Normal Maps | Stage lighting picks out surface detail from the costume’s normal maps. |
| Charizard Tail Light | The animated tail flame casts warm light on nearby fighters and stage surfaces. This also works on ordinary Charizard costumes with both fighter switches off. |

Set the fighter switches before starting a match so REX can load the prepared costumes. Either fighter switch selects the enhanced body when one exists. With both off, REX loads the original body. Each enhanced fighter keeps its last lighting result while the renderer updates one visible fighter per frame.

The add-on registers the switches on the main page of both the offline and netplay menus. The costume loader passes their values to the Wii renderer. [Menu definitions](FighterLighting/addon/Definition.xml) · [Costume hooks](FighterLighting/Costume.asm) · [Renderer](FighterLighting/Lighting.c) · [Charizard light](FighterLighting/StageFlame.h)

## Build and sync a Wii SD card

On Windows, install Python 3.11 or later with NumPy (`py -3 -m pip install numpy`), Dolphin with `DolphinTool.exe`, and .NET Framework 4.8. The archive input also needs 7-Zip. The renderer is compiled, and the build uses the Code Menu Builder, GCTRealMate and BrawlLib from the Wii release.

From the repository root, run the following with the paths to your clean release, disc and removable SD card.

```bat
Build-and-Sync-Vanilla-REX.cmd --base "C:\Games\REX Release 0½ Hotfix 1 - Wii" --iso "C:\Games\Brawl.iso" --dolphin-tool "C:\Dolphin\DolphinTool.exe" --card E:/
```

You can pass `--archive "C:\Games\REX Release 0½ Hotfix 1 - Wii.rar"` in place of `--base`. Run with `--build-only` to create the ready-to-copy SD layout under `.vanilla-rex\sd`. To include a split USB-loader disc, pass `--wbfs "C:\Games\wbfs\Super Smash Bros. Brawl [RSBE01]"`.

In the **MFF workspace**, run the root `Build-and-Sync-Vanilla-REX.cmd` directly. It uses the original Wii release archive, bundled tools, `..\Brawl.iso`, and the local split WBFS if present. The default card is `D:/`. The first build prepares the full roster. Later builds check each costume and its artwork and rebuild the affected files.

Sync checks file contents, including on cards previously used for MFF. Before replacing a file or removing an extra loose asset from `rex_\pf`, it saves the old copy under `.vanilla-rex\card-backups` on the PC.

## Build normal maps for a character

The roster builder reads the release’s costume PACs and fills missing stock slots from the Brawl disc. It derives Wii normal maps from diffuse textures and applies any hand-authored PNGs for that fighter and slot. R.O.B. slot 06 includes two editable maps. [Character art and single-costume build instructions](NormalMaps/README.md)

## Rebuild or verify the renderer

To rebuild the resident plugin after changing the C code, run `py -3 FighterLighting\BuildRenderer.py --zig C:\Tools\zig.exe` with Zig 0.14.1. Run the SD build again to install it. To exercise the assembled costume hooks, self-shadow and normal-map response, and Charizard’s animated light, install the optional Python `unicorn` package and run `py -3 FighterLighting\test_runtime.py .vanilla-rex\sd`.

## License

Original content is licensed under MIT unless it is a derivative of content under a license like GPL in which case it inherits that license

The character builder uses the Wii release’s BrawlLib and includes its OpenTK runtime dependency. [OpenTK license](FighterLighting/lib/OpenTK-LICENSE.txt)

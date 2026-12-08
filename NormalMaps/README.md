# Character normal maps

The full build generates directional lighting textures for supported fighter materials. To paint a costume, start by exporting its editable tangent-space PNGs. This example prepares Mario and R.O.B. in the MFF workspace. In a standalone checkout, also pass the `--base`, `--iso`, and `--dolphin-tool` options used for your SD build.

```bat
Build-and-Sync-Vanilla-REX.cmd --seed mario ROB
```

Open `NormalMaps/<fighter>/<slot>/<diffuse texture>.png`. For example, `FitRobot06.pac` uses the `ROB/06` directory. A flat normal is RGB (128, 128, 255). Red points along positive U, green points up, and blue points out of the surface. Match the orientation and aspect ratio of the diffuse texture. The builder encodes the lighting weights in RGB565 at up to 128 pixels on the longest side. [R.O.B. body A](ROB/06/FitRobot_BodyA.png) · [R.O.B. body B](ROB/06/FitRobot_BodyB.png)

Seeding writes missing PNGs and keeps existing artwork. Run the build again without `--seed` to apply edits. Removing a PNG restores the detail derived from its diffuse texture. Use `--normals "C:\Art\NormalMaps"` on both commands to keep artwork outside the checkout. The build writes separate costumes under `rex_\pf\rxlight` so a fighter with both global switches off can load the stock costume.

## Build a single costume

For an artist preview, select body materials from an original version 9 fighter MDL0. The following command rebuilds a separate R.O.B. slot 06 PAC using the two supplied maps. Create the output directory first. This tool also needs FFmpeg on PATH or the path to `ffmpeg.exe` in the `FFMPEG` environment variable.

```bat
py -3 FighterLighting\MakeSkin.py "C:\Art\original\FitRobot06.pac" "C:\Art\preview\FitRobot06.pac" --release "C:\Games\REX Release 0½ Hotfix 1 - Wii" --materials "^(bodyA|bodyB1)$" --strength 4.5 --normals "NormalMaps\ROB\06"
```

Selected materials must share a scene light set and have UV0, a spare texture slot, a free second color channel, four free TEV stages, and three free swap tables. `--strength` sets the slopes generated for diffuse textures without supplied artwork.

For vanilla `FitPokeLizardon00.pac`, use `--materials "^BodyM1$" --flame FireN 26` to light Charizard’s body from the animated tail bone. The radius is in model units. This takes two additional TEV stages and a free constant color. The global **Charizard Tail Light** switch controls the flame.

For a one-costume test on a built SD card, copy the preview PAC to `rex_\pf\rxlight\<fighter>\<original filename>` and turn on **Fighter Self-Shadows** or **Fighter Normal Maps** before starting a match.

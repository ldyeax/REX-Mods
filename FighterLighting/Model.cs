using System;
using System.Collections.Generic;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text.RegularExpressions;
using BrawlLib.Imaging;
using BrawlLib.Internal;
using BrawlLib.Modeling;
using BrawlLib.SSBB.ResourceNodes;
using BrawlLib.SSBB.Types;
using BrawlLib.Wii.Graphics;

// BrawlLib owns ARC compression, BRRES dictionaries and the GX display lists.
partial class Model
{
    static void Write(BinaryWriter w, Vector3 v) { w.Write(v._x); w.Write(v._y); w.Write(v._z); }
    static BRRESNode Models(ResourceNode arc)
    {
        return arc.Children.OfType<BRRESNode>().Single(n => n.FileType == ARCFileType.ModelData && n.FileIndex == 0 && n.GroupID == 0);
    }
    static unsafe void Extract(ResourceNode arc, MDL0Node m, MDL0ObjectNode[] shapes, string dir, Regex materials, bool global = false)
    {
        var matrices = new SortedDictionary<int, Matrix>();
        var triangles = typeof(PrimitiveManager).GetField("_triangles", BindingFlags.NonPublic | BindingFlags.Instance);
        var selected = m.MaterialList.Cast<MDL0MaterialNode>().Where(n => materials.IsMatch(n.Name)).ToArray();
        var lightSets = selected.Select(mat => (int)mat.LightSetIndex).Distinct().ToArray();
        if (!global && (lightSets.Length != 1 || lightSets[0] < 0 || lightSets[0] >= 128))
            throw new InvalidDataException("The selected materials must share a valid scene light set.");
        int light = global ? selected.Select(n => (int)n.LightSetIndex).Where(n => n >= 0 && n < 128)
            .GroupBy(n => n).OrderByDescending(g => g.Count()).Select(g => g.Key).FirstOrDefault() : lightSets[0];
        File.WriteAllBytes(Path.Combine(dir, "light-set"), new byte[] { (byte)light });
        if (!global) foreach (var mat in selected)
        {
            var reference = (MDL0MaterialRefNode)mat.Children[0];
            if (reference.Coordinates != TexSourceRow.TexCoord0)
                throw new InvalidDataException("The diffuse texture must use UV0 on " + mat.Name);
            var tex = arc.FindChildrenByClassType(null, typeof(TEX0Node)).Cast<TEX0Node>().First(n => n.Name == reference.Texture);
            using (var bmp = tex.GetImage(0)) bmp.Save(Path.Combine(dir, tex.Name + ".png"), ImageFormat.Png);
        }
        for (int i = 0; i < shapes.Length; ++i)
        {
            var o = shapes[i];
            var visibility = o.DrawCalls.Cast<DrawCall>().Where(d => materials.IsMatch(d.Material))
                .Select(d => d.VisibilityBoneNode).Distinct().ToArray();
            if (!global && (visibility.Length != 1 || visibility[0] == null))
                throw new InvalidDataException("Expected one visibility bone on " + o.Name);
            var vis = visibility.Length == 1 ? visibility[0] : null;
            var pm = o._manager;
            if (!global && (pm._faceData[1] == null || pm._faceData[4] == null))
                throw new InvalidDataException("Missing normals or UV0 on " + o.Name);
            var primitive = (GLPrimitive)triangles.GetValue(pm);
            var tris = primitive == null && global ? new uint[0] : primitive._indices;
            using (var w = new BinaryWriter(File.Create(Path.Combine(dir, i + ".mesh"))))
            {
                w.Write(pm._pointCount); w.Write(tris.Length);
                w.Write(vis == null ? 65535 : vis.BoneIndex); w.Write(vis == null || vis.Visible ? 1 : 0);
                var vi = (ushort*)pm._indices.Address;
                var uv = pm._faceData[4] == null ? null : (Vector2*)pm._faceData[4].Address;
                var normals = pm._faceData[1] == null ? null : (Vector3*)pm._faceData[1].Address;
                for (int j = 0; j < pm._pointCount; ++j)
                {
                    var v = o.Vertices[vi[j]];
                    var node = o.MatrixNode ?? v.MatrixNode;
                    if (node == null && global) node = m.BoneCache.First();
                    if (node == null) throw new InvalidDataException("Missing matrix on " + o.Name);
                    var bone = node as MDL0BoneNode;
                    matrices[node.NodeIndex] = bone == null ? Matrix.Identity : bone.BindMatrix;
                    w.Write(node.NodeIndex); Write(w, v.Position); Write(w, normals == null ? new Vector3(0,0,1) : normals[j]);
                    w.Write(uv == null ? 0f : uv[j]._x); w.Write(uv == null ? 0f : uv[j]._y);
                }
                foreach (uint j in tris) w.Write(j);
            }
        }
        using (var w = new BinaryWriter(File.Create(Path.Combine(dir, "matrices"))))
        foreach (var pair in matrices)
        {
            var mat = pair.Value;
            Vector3 origin = mat * new Vector3();
            w.Write(pair.Key); Write(w, origin);
            Write(w, mat * new Vector3(1,0,0) - origin);
            Write(w, mat * new Vector3(0,1,0) - origin);
            Write(w, mat * new Vector3(0,0,1) - origin);
        }
    }
    static int FlameColorRegister(MDL0MaterialNode mat)
    {
        var used = new bool[4];
        foreach (var stage in mat.ShaderNode.Children.Cast<MDL0TEVStageNode>().Take(mat.ActiveShaderStages))
        {
            int color = (int)stage.ConstantColorSelection, alpha = (int)stage.ConstantAlphaSelection;
            if (color >= 12 && stage.AnyConstantColorSourceUsed()) used[color & 3] = true;
            if (alpha >= 16 && stage.AnyConstantAlphaSourceUsed()) used[alpha & 3] = true;
        }
        int index = Array.FindLastIndex(used, taken => !taken);
        if (index < 0) throw new InvalidDataException("Flame lighting needs a free TEV constant on " + mat.Name);
        return index;
    }
    static MDL0ShaderNode LightShader(MDL0ShaderNode original, int stages, int texture, int flameColor)
    {
        var shader = new MDL0ShaderNode();
        shader.Initialize(null, original.WorkingUncompressed);
        original.Parent.AddChild(shader);
        while (shader.Children.Count > stages) shader.Children.Last().Remove();
        foreach (var s in shader.Children.Cast<MDL0TEVStageNode>())
            if (s.RasterSwap != TevSwapSel.Swap0 || s.TextureSwap != TevSwapSel.Swap0)
                throw new InvalidDataException("Directional lighting needs three free swap tables");
        int extra = flameColor < 0 ? 4 : 6;
        if (stages + extra > 16 || texture >= 8) throw new InvalidDataException("GX material is full");
        // Each monochrome swap extracts one basis coefficient from texture and raster.
        shader.Swap1Red = shader.Swap1Green = shader.Swap1Blue = ColorChannel.Red;
        shader.Swap2Red = shader.Swap2Green = shader.Swap2Blue = ColorChannel.Green;
        shader.Swap3Red = shader.Swap3Green = shader.Swap3Blue = ColorChannel.Blue;
        typeof(MDL0ShaderNode).GetProperty("TextureRef" + texture).SetValue(shader, true, null);
        for (int i = 0; i < extra; ++i)
        {
            var stage = new MDL0TEVStageNode();
            shader.AddChild(stage); stage.Default();
            stage.AlphaSelectionA = stage.AlphaSelectionB = stage.AlphaSelectionC = AlphaArg.Zero;
            stage.AlphaSelectionD = AlphaArg.OutputAlpha;
            stage.ColorSelectionA = ColorArg.Zero;
            if (i < 3)
            {
                stage.TextureEnabled = true;
                stage.TextureMapID = (TexMapID)texture; stage.TextureCoordID = TexCoordID.TexCoord0;
                stage.RasterColor = ColorSelChan.LightChannel1;
                stage.TextureSwap = stage.RasterSwap = (TevSwapSel)(i + 1);
                stage.ColorSelectionB = ColorArg.TextureColor; stage.ColorSelectionC = ColorArg.RasterColor;
                stage.ColorSelectionD = i == 0 ? ColorArg.Zero : ColorArg.Color2;
                stage.ColorRegister = TevColorRegID.Color2;
            }
            else if (i == 3)
            {
                stage.ColorSelectionB = ColorArg.OutputColor; stage.ColorSelectionC = ColorArg.Color2;
                stage.ColorSelectionD = ColorArg.Zero; stage.ColorScale = TevScale.MultiplyBy2;
            }
            else if (i == 4)
            {
                // Fire reflectance = fire tint * (0.5 + 0.5 * diffuse albedo).
                stage.TextureEnabled = true;
                stage.TextureMapID = TexMapID.TexMap0; stage.TextureCoordID = TexCoordID.TexCoord0;
                stage.ConstantColorSelection = (TevKColorSel)((int)TevKColorSel.ConstantColor0_RGB + flameColor);
                stage.ColorSelectionB = ColorArg.TextureColor;
                stage.ColorSelectionC = stage.ColorSelectionD = ColorArg.ConstantColorSelection;
                stage.ColorScale = TevScale.DivideBy2; stage.ColorRegister = TevColorRegID.Color2;
            }
            else
            {
                stage.RasterColor = ColorSelChan.LightChannel1;
                stage.ColorSelectionB = ColorArg.Color2; stage.ColorSelectionC = ColorArg.RasterAlpha;
                stage.ColorSelectionD = ColorArg.OutputColor;
            }
        }
        return shader;
    }
    static void AddTexture(BRRESNode brres, string path)
    {
        var tex = new TEX0Node();
        tex.Initialize(null, BrawlLib.Internal.IO.FileMap.FromFile(path));
        brres.GetOrCreateFolder<TEX0Node>().AddChild(tex);
        tex.Name = Path.GetFileNameWithoutExtension(path);
    }
    static RGBAPixel Marker(int id)
    {
        return new RGBAPixel((byte)(128 + (id >> 12)), (byte)(128 + ((id >> 8) & 15)), 128, (byte)id);
    }
    static unsafe void BindColors(MDL0ObjectNode[] shapes, string dir, byte[] rig)
    {
        for (int i = 0; i < shapes.Length; ++i)
        {
            var o = shapes[i]; var pm = o._manager;
            if (o._colorSet[1] != null) throw new InvalidDataException("Color1 in use: " + o.Name);
            if (pm._faceData[2] == null)
            {
                pm._faceData[2] = new UnsafeBuffer(pm._pointCount * 4);
                var p = (uint*)pm._faceData[2].Address;
                for (int j = 0; j < pm._pointCount; ++j) p[j] = uint.MaxValue;
                o.SetEditedColors(0, true);
            }
            pm._faceData[3] = new UnsafeBuffer(pm._pointCount * 4);
            var pixels = (RGBAPixel*)pm._faceData[3].Address;
            using (var r = new BinaryReader(File.OpenRead(Path.Combine(dir, i + ".indices"))))
                for (int j = 0; j < pm._pointCount; ++j) pixels[j] = Marker(r.ReadUInt16());
            o.SetEditedColors(1, true);
            var color = o._colorSet[1];
            color.Name = "RXL_" + i;
            for (int j = 0; j < color.Colors.Length; ++j)
                if (!color.Colors[j].Equals(Marker(j))) throw new InvalidDataException("Color index order");
            int field = 0x40 + 40 + i * 16;
            rig[field] = (byte)(color.Index >> 8); rig[field + 1] = (byte)color.Index;
        }
    }
    static unsafe void Build(ResourceNode arc, MDL0Node m, MDL0ObjectNode[] shapes, string dir, Regex materials, string output, string compact)
    {
        var rig = File.ReadAllBytes(Path.Combine(dir, "rig.bin"));
        bool flame = rig[0x43] == (byte)'3';
        BindColors(shapes, dir, rig);
        var cache = new Dictionary<string, MDL0ShaderNode>();
        var textures = arc.Children.OfType<BRRESNode>().Single(n => n.FileType == ARCFileType.TextureData && n.GroupID == 0);
        if (compact != null)
        {
            // Shadow Charizard's full-resolution body has an entirely opaque
            // RGBA8 channel. RGB565 saves 512 KiB in its fighter resource heap.
            var old = textures.GetOrCreateFolder<TEX0Node>().Children.Cast<TEX0Node>().Single(t => t.Name == compact);
            using (var image = old.GetImage(0))
            {
                for (int y = 0; y < image.Height; y++)
                    for (int x = 0; x < image.Width; x++)
                        if (image.GetPixel(x, y).A != 255) throw new InvalidDataException("Diffuse texture uses alpha");
                var replacement = new TEX0Node();
                replacement.Initialize(null, BrawlLib.Wii.Textures.TextureConverter.RGB565.EncodeTEX0Texture(image, old.LevelOfDetail));
                var parent = old.Parent;
                old.Remove(); parent.AddChild(replacement); replacement.Name = compact;
            }
        }
        foreach (var path in Directory.GetFiles(dir, "RXN_*.tex0")) AddTexture(textures, path);
        foreach (var mat in m.MaterialList.Cast<MDL0MaterialNode>().Where(n => materials.IsMatch(n.Name)))
        {
            var baseRef = (MDL0MaterialRefNode)mat.Children[0];
            int idx = mat.Children.Count;
            int flameColor = flame ? FlameColorRegister(mat) : -1;
            string key = mat.Shader + "/" + mat.ActiveShaderStages + "/" + idx + "/" + flameColor;
            MDL0ShaderNode shader;
            if (!cache.TryGetValue(key, out shader))
                cache.Add(key, shader = LightShader(mat.ShaderNode, mat.ActiveShaderStages, idx, flameColor));
            var normal = new MDL0MaterialRefNode();
            mat.AddChild(normal); normal.Default();
            normal.Texture = "RXN_" + baseRef.Texture;
            normal.Coordinates = TexSourceRow.TexCoord0;
            normal.UWrapMode = baseRef.UWrapMode; normal.VWrapMode = baseRef.VWrapMode;
            mat.ShaderNode = shader; mat.ActiveShaderStages = shader.Children.Count;
            mat.LightChannel1.RasterColorEnabled = true;
            mat.C2ColorMaterialSource = GXColorSrc.Vertex; mat.C2ColorEnabled = false;
            if (flame)
            {
                typeof(MDL0MaterialNode).GetProperty("ConstantColor" + flameColor)
                    .SetValue(mat, new GXColorS10 { R = 255, G = 115, B = 42, A = 255 }, null);
                mat.LightChannel1.RasterAlphaEnabled = true;
                mat.C2AlphaMaterialSource = GXColorSrc.Vertex; mat.C2AlphaEnabled = false;
            }
        }
        string rigPath = Path.Combine(dir, "RexLightRig.tex0");
        File.WriteAllBytes(rigPath, rig); AddTexture(Models(arc), rigPath);
        arc.Name = Path.GetFileNameWithoutExtension(output);
        arc.Export(output);
    }
    [System.Runtime.InteropServices.DllImport("kernel32.dll")]
    static extern uint SetErrorMode(uint flags);
    [STAThread]
    static int Main(string[] args)
    {
        try
        {
            SetErrorMode(0x8003); // Report native errors to the batch process.
            var settings = typeof(MDL0Node).Assembly.GetType("BrawlLib.Properties.Settings");
            settings.GetProperty("HideMDL0Errors").SetValue(settings.GetProperty("Default").GetValue(null,null),true,null);
            Dispatch(args);
            return 0;
        }
        catch (Exception e) { Console.Error.WriteLine(e); return 1; }
    }
    static void Dispatch(string[] args)
    {
        if (args[0].StartsWith("global-")) { GlobalCommand(args); return; }
        using (var arc = NodeFactory.FromFile(null, Path.GetFullPath(args[1])))
        {
            var model = (MDL0Node)Models(arc).FindChildrenByClassType(null, typeof(MDL0Node)).Single();
            model.GetChildrenRecursive();
            var regex = new Regex(args[3]);
            var shapes = model.FindChildrenByClassType(null, typeof(MDL0ObjectNode)).Cast<MDL0ObjectNode>()
                .Where(o => o.DrawCalls.Cast<DrawCall>().Any(d => regex.IsMatch(d.Material))).ToArray();
            if (model.Version != 9 || shapes.Length == 0) throw new InvalidDataException("Expected v9 fighter body meshes");
            if (args[0] == "extract")
            {
                if (args.Length > 4)
                {
                    var bone = model.BoneCache.Cast<MDL0BoneNode>().SingleOrDefault(b => b.Name == args[4]);
                    if (bone == null) throw new InvalidDataException("Missing flame bone " + args[4]);
                    File.WriteAllText(Path.Combine(args[2], "flame-node"), bone.NodeIndex.ToString());
                }
                Extract(arc, model, shapes, args[2], regex);
            }
            else if (args[0] == "build") Build(arc, model, shapes, args[2], regex, args[4], args.Length > 5 ? args[5] : null);
            else throw new ArgumentException("Unknown operation");
        }
    }
}

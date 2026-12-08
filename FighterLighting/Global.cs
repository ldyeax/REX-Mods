using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using BrawlLib.Internal;
using BrawlLib.Modeling;
using BrawlLib.SSBB.ResourceNodes;
using BrawlLib.Wii.Graphics;
using BrawlLib.Wii.Textures;
using BrawlLib.Wii.Compression;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Threading.Tasks;

partial class Model
{
    // The vertex alpha contains smooth, shadowed diffuse lighting for materials
    // without a diffuse UV, or with TEV stages already reserved for an effect.
    static MDL0ShaderNode SmoothShader(MDL0ShaderNode original, int stages)
    {
        var shader = new MDL0ShaderNode();
        shader.Initialize(null, original.WorkingUncompressed);
        original.Parent.AddChild(shader);
        while (shader.Children.Count > stages) shader.Children.Last().Remove();
        var stage = new MDL0TEVStageNode();
        shader.AddChild(stage); stage.Default();
        stage.RasterColor = ColorSelChan.LightChannel1;
        stage.ColorSelectionA = stage.ColorSelectionD = ColorArg.Zero;
        stage.ColorSelectionB = ColorArg.OutputColor; stage.ColorSelectionC = ColorArg.RasterAlpha;
        stage.ColorScale = TevScale.MultiplyBy2;
        stage.AlphaSelectionA = stage.AlphaSelectionB = stage.AlphaSelectionC = AlphaArg.Zero;
        stage.AlphaSelectionD = AlphaArg.OutputAlpha;
        return shader;
    }

    static void GlobalMesh(BRRESNode brres, string folder, bool build)
    {
        var mdl = (MDL0Node)brres.FindChildrenByClassType(null, typeof(MDL0Node)).Single();
        mdl.GetChildrenRecursive();
        if (mdl.Version == 8) mdl.Version = 9;
        if (mdl.Version != 9) throw new InvalidDataException("Unsupported fighter model version " + mdl.Version);
        var objects = mdl.PolygonList.Cast<MDL0ObjectNode>().ToArray();
        var mats = mdl.MaterialList.Cast<MDL0MaterialNode>();
        var receivers = new Dictionary<MDL0MaterialNode, MDL0MaterialRefNode>();
        foreach (var mat in mats)
        {
            var bound = objects.Where(o => o.DrawCalls.Cast<DrawCall>().Any(d => d.MaterialNode == mat)).ToArray();
            if (bound.Length == 0 || mat.ShaderNode == null || mat.ActiveShaderStages >= 16 ||
                bound.Any(o => o._colorSet[1] != null || o._manager._pointCount == 0)) continue;
            var tex = mat.Children.Cast<MDL0MaterialRefNode>().FirstOrDefault(r => r.Coordinates == TexSourceRow.TexCoord0);
            if (mat.Children.Count >= 8 || mat.ActiveShaderStages > 12 || bound.Any(o => o._manager._faceData[4] == null) ||
                mat.ShaderNode.Children.Cast<MDL0TEVStageNode>().Take(mat.ActiveShaderStages)
                    .Any(t => t.RasterSwap != TevSwapSel.Swap0 || t.TextureSwap != TevSwapSel.Swap0)) tex = null;
            receivers.Add(mat, tex);
        }
        var selected = objects.Where(o => o.DrawCalls.Cast<DrawCall>().Any(d => receivers.ContainsKey(d.MaterialNode))).ToArray();
        if (selected.Length == 0) throw new InvalidDataException("No lightable fighter geometry in " + mdl.Name);
        if (!build)
        {
            var names = receivers.Keys.Select(m => Regex.Escape(m.Name));
            Extract(brres, mdl, selected, folder, new Regex("^(?:" + string.Join("|", names) + ")$"), true);
            File.WriteAllLines(Path.Combine(folder, "maps.txt"), receivers.Values.Where(r => r != null)
                .Select(r => r.Texture).Distinct().OrderBy(s => s, StringComparer.Ordinal));
            return;
        }
        var rig = File.ReadAllBytes(Path.Combine(folder, "rig.bin"));
        BindColors(selected, folder, rig);
        var shaders = new Dictionary<string, MDL0ShaderNode>();
        foreach (var pair in receivers)
        {
            var mat = pair.Key; var reference = pair.Value;
            int slot = reference == null ? -1 : mat.Children.Count;
            string key = mat.Shader + "/" + mat.ActiveShaderStages + "/" + slot;
            MDL0ShaderNode shader;
            if (!shaders.TryGetValue(key, out shader))
            {
                shader = reference == null ? SmoothShader(mat.ShaderNode, mat.ActiveShaderStages) :
                    LightShader(mat.ShaderNode, mat.ActiveShaderStages, slot, -1);
                shaders.Add(key, shader);
            }
            if (reference != null)
            {
                var normal = new MDL0MaterialRefNode();
                mat.AddChild(normal); normal.Default();
                normal.Texture = "RXN_" + reference.Texture;
                normal.Coordinates = TexSourceRow.TexCoord0;
                normal.UWrapMode = reference.UWrapMode; normal.VWrapMode = reference.VWrapMode;
            }
            mat.ShaderNode = shader; mat.ActiveShaderStages = shader.Children.Count;
            mat.LightChannel1.RasterColorEnabled = mat.LightChannel1.RasterAlphaEnabled = true;
            mat.C2ColorMaterialSource = mat.C2AlphaMaterialSource = GXColorSrc.Vertex;
            mat.C2ColorEnabled = mat.C2AlphaEnabled = false;
        }
        string rigPath = Path.Combine(folder, "RexLightRig.tex0");
        File.WriteAllBytes(rigPath, rig); AddTexture(brres, rigPath);
        brres.Export(Path.Combine(folder, "lit.brres"));
    }

    static byte NormalByte(double v) { return (byte)Math.Round(255*Math.Max(0,Math.Min(1,(v+1)*.5))); }

    static unsafe void NormalTexture(BRRESNode brres, string name, TEX0Node texture, string edit, string seed,
                                     int generatedLimit)
    {
        var maps = brres.GetOrCreateFolder<TEX0Node>();
        var old = maps.Children.OfType<TEX0Node>().FirstOrDefault(t => t.Name == "RXN_" + name);
        bool supplied = edit.Length != 0 && File.Exists(edit);
        bool decode = !supplied && old != null && seed.Length != 0;
        using (var source = supplied ? new Bitmap(edit) : decode ? old.GetImage(0) :
                            texture == null ? new Bitmap(4, 4) : texture.GetImage(0))
        {
            double limit = supplied || seed.Length!=0 ? 128.0 : generatedLimit;
            double ratio = Math.Min(1, limit / Math.Max(source.Width, source.Height));
            int w = Math.Max(4, 4 * (int)Math.Round(source.Width * ratio / 4));
            int h = Math.Max(4, 4 * (int)Math.Round(source.Height * ratio / 4));
            using (var bmp = new Bitmap(w, h, PixelFormat.Format32bppArgb))
            {
                using (var g = Graphics.FromImage(bmp))
                {
                    g.InterpolationMode = System.Drawing.Drawing2D.InterpolationMode.HighQualityBicubic;
                    g.CompositingMode = System.Drawing.Drawing2D.CompositingMode.SourceCopy;
                    if (source.Width==w && source.Height==h) g.DrawImageUnscaled(source,0,0);
                    else g.DrawImage(source, 0, 0, w, h);
                }
                var data = bmp.LockBits(new Rectangle(0, 0, w, h), ImageLockMode.ReadWrite, PixelFormat.Format32bppArgb);
                var height = new float[w*h]; var alpha = new byte[w*h];
                for (int y = 0; y < h; ++y)
                {
                    byte* px = (byte*)data.Scan0 + y*data.Stride;
                    for (int x = 0; x < w; ++x, px += 4) {
                        height[y*w+x] = (.2126f*px[2]+.7152f*px[1]+.0722f*px[0])/255;
                        alpha[y*w+x] = px[3];
                    }
                }
                for (int y = 0; y < h; ++y)
                {
                    byte* px = (byte*)data.Scan0 + y*data.Stride;
                    for (int x = 0; x < w; ++x, px += 4)
                    {
                        int l=y*w+Math.Max(0,x-1), r=y*w+Math.Min(w-1,x+1);
                        int t=Math.Max(0,y-1)*w+x, b=Math.Min(h-1,y+1)*w+x;
                        double gain = 1.7*Math.Min(Math.Min(alpha[l],alpha[r]),Math.Min(alpha[t],alpha[b]))/255;
                        double du=(height[l]-height[r])*gain, dv=(height[t]-height[b])*gain, z=1;
                        if (supplied) {
                            du=px[2]/127.5-1; dv=1-px[1]/127.5; z=px[0]/127.5-1;
                        } else if (decode) {
                            double r0=Math.Sqrt(px[2]/255.0), g0=Math.Sqrt(px[1]/255.0), b0=Math.Sqrt(px[0]/255.0);
                            du=.81649658*r0-.40824829*(g0+b0); dv=.70710678*(g0-b0); z=.57735027*(r0+g0+b0);
                        }
                        if (seed.Length!=0) {
                            double n=Math.Max(1e-10,Math.Sqrt(du*du+dv*dv+z*z));
                            px[2]=NormalByte(du/n); px[1]=NormalByte(-dv/n); px[0]=NormalByte(z/n); px[3]=255;
                            continue;
                        }
                        double a=Math.Max(0,.57735027*z+.81649658*du);
                        double c=Math.Max(0,.57735027*z-.40824829*du+.70710678*dv);
                        double d=Math.Max(0,.57735027*z-.40824829*du-.70710678*dv);
                        double sum=a*a+c*c+d*d;
                        if (sum<1e-12) { a=c=d=1; sum=3; }
                        px[2]=(byte)Math.Round(255*a*a/sum); px[1]=(byte)Math.Round(255*c*c/sum);
                        px[0]=(byte)Math.Round(255*d*d/sum); px[3]=255;
                    }
                }
                bmp.UnlockBits(data);
                if (seed.Length!=0) {
                    Directory.CreateDirectory(Path.GetDirectoryName(seed));
                    if (!File.Exists(seed)) using (var stream = new FileStream(seed,FileMode.CreateNew))
                        bmp.Save(stream,ImageFormat.Png);
                    return;
                }
                var result = new TEX0Node();
                result.Initialize(null, TextureConverter.RGB565.EncodeTEX0Texture(bmp, 1));
                if (old!=null) old.Remove();
                maps.AddChild(result); result.Name = "RXN_" + name;
            }
        }
    }

    // The stock Peach 44 yellow-eye strips use 0xFF for twelve normal indices.
    // Both meshes have 61 normals. Other corners at the identical positions
    // give the original normal indices: positions 0,1,2,3 use 2,1,0,3.
    const int Peach44Size = 938560;
    static bool RepairStockNormals(byte[] arc)
    {
        if (arc.Length != Peach44Size) return false;
        using (var sha = SHA256.Create())
        {
            var hash = BitConverter.ToString(sha.ComputeHash(arc)).Replace("-", "");
            if (hash != "01AC4DA124E7F95FE78A2A11912D6F4A2FA632E32A4C3EF44F45E566DBAB0877") return false;
        }
        byte[] normalByPosition = { 2, 1, 0, 3 };
        // Offsets are relative to the model BRRES at ARC + 0x60. Each corner
        // contains seven byte indices, beginning with position and normal.
        foreach (var strip in new[] { new[] {0x30172, 4}, new[] {0x304A9, 2},
                                      new[] {0x306E4, 4}, new[] {0x30ACA, 2} })
            for (int j = 0; j < strip[1]; j++)
            {
                int index = 0x60 + strip[0] + 7*j;
                arc[index] = normalByPosition[arc[index-1]];
            }
        return true;
    }

    static void UnpackCostume(string source, string output, bool repairedOnly)
    {
        using (var arc = NodeFactory.FromFile(null, source))
        {
            var data = arc.WorkingUncompressed;
            if (repairedOnly && data.Length != Peach44Size) return;
            var bytes = new byte[data.Length];
            Marshal.Copy(data.Address, bytes, 0, data.Length);
            bool repaired = RepairStockNormals(bytes);
            if (repairedOnly && !repaired) return;
            Directory.CreateDirectory(Path.GetDirectoryName(output));
            File.WriteAllBytes(output, bytes);
        }
    }

    static unsafe void GlobalCommand(string[] args)
    {
        if (args[0]=="global-repair-preview") {
            UnpackCostume(args[1], args[2], true);
            return;
        }
        if (args[0]=="global-unpack") {
            Parallel.ForEach(File.ReadAllLines(args[1]),new ParallelOptions {MaxDegreeOfParallelism=8},line=>{
                var p=line.Split('\t');
                UnpackCostume(p[0],p[1],false);
            });
            return;
        }
        if (args[0]=="global-pack") {
            using(var arc=NodeFactory.FromFile(null,Path.GetFullPath(args[1])))
            using(var stream=File.Create(args[2])) {
                var data=arc.WorkingUncompressed;
                BrawlLib.Wii.Compressor.Compact(CompressionType.ExtendedLZ77,data.Address,data.Length,stream,arc);
            }
            return;
        }
        using (var node = NodeFactory.FromFile(null, Path.GetFullPath(args[1])))
        {
            var brres = (BRRESNode)node;
            if (args[0] == "global-extract" || args[0] == "global-build")
                GlobalMesh(brres, args[2], args[0] == "global-build");
            else if (args[0] == "global-textures" || args[0]=="global-seed")
            {
                var textures = brres.GetOrCreateFolder<TEX0Node>().Children.Cast<TEX0Node>().ToDictionary(t => t.Name);
                foreach (var line in File.ReadAllLines(args[2]))
                {
                    var req=line.Split('\t');
                    TEX0Node t; textures.TryGetValue(req[0], out t);
                    NormalTexture(brres, req[0], t, args[0]=="global-seed" ? "" : req[1],
                                  args[0]=="global-seed" ? req[1] : "", args.Length>4 ? int.Parse(args[4]) : 64);
                }
                if (args[0]=="global-textures") brres.Export(args[3]);
            }
            else throw new ArgumentException("Unknown global lighting operation");
        }
    }
}

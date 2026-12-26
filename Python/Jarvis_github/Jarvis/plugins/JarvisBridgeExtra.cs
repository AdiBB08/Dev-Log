using System;
using System.IO;
using UnityEditor;
using UnityEditor.Animations;
using UnityEngine;

public static partial class JarvisBridge
{
    static string ApplyExtra(Op o)
    {
        string op = (o.op ?? "").ToLowerInvariant();
        switch (op)
        {
            case "refresh":
                AssetDatabase.Refresh();
                return null;

            case "texture":
            {
                var go = Find(o.name);
                if (go == null) return "Objekt nicht gefunden";
                ApplyTexture(go, o);
                return null;
            }

            case "animate":
            {
                var go = Find(o.name);
                if (go == null) return "Objekt nicht gefunden";
                return Animate(go, o);
            }

            case "set_props":
            {
                var go = Find(o.name);
                if (go == null) return "Objekt nicht gefunden";
                var ty = ResolveType(o.component);
                if (ty == null) return "Komponente nicht gefunden: " + o.component;
                var c = go.GetComponent(ty);
                if (c == null) return "Komponente nicht am Objekt: " + o.component;
                ApplyProps(c, o.props);
                return null;
            }

            case "instantiate":
                return InstantiateAsset(o);

            default:
                return ApplyAgent(o);
        }
    }


    static void ApplyProps(Component c, string json)
    {
        if (c == null || string.IsNullOrEmpty(json)) return;
        try
        {
            Undo.RecordObject(c, "Jarvis props");
            JsonUtility.FromJsonOverwrite(json, c);
        }
        catch (Exception) { }
    }

    static void ApplyExtras(GameObject go, Op o)
    {
        if (!string.IsNullOrEmpty(o.tag))
        {
            try { go.tag = o.tag; }
            catch (Exception)
            {
                try
                {
                    UnityEditorInternal.InternalEditorUtility.AddTag(o.tag);
                    go.tag = o.tag;
                }
                catch (Exception) { }
            }
        }
        if (o.trigger)
            foreach (var c in go.GetComponents<Collider>()) c.isTrigger = true;
        if (o.kinematic)
        {
            var rb = go.GetComponent<Rigidbody>();
            if (rb == null) rb = Undo.AddComponent<Rigidbody>(go);
            rb.isKinematic = true;
        }
        if (!string.IsNullOrEmpty(o.texture)) ApplyTexture(go, o);
    }

    static void EnsureFolder(string f)
    {
        if (!AssetDatabase.IsValidFolder(f)) AssetDatabase.CreateFolder("Assets", f.Substring(7));
    }

    static string Safe(string s)
    {
        var sb = new System.Text.StringBuilder();
        foreach (char ch in s) sb.Append(char.IsLetterOrDigit(ch) ? ch : '_');
        return sb.ToString();
    }

    static Color ParseCol(string s, Color fallback)
    {
        if (string.IsNullOrEmpty(s)) return fallback;
        Color c;
        if (ColorUtility.TryParseHtmlString(s.Trim(), out c)) return c;
        if (ColorUtility.TryParseHtmlString("#" + s.Trim(), out c)) return c;
        return fallback;
    }

    static Color Dark(Color a) { return new Color(a.r * 0.55f, a.g * 0.55f, a.b * 0.55f, 1f); }


    static Color Pixel(string pat, int x, int y, int n, Color a, Color b)
    {
        switch (pat)
        {
            case "checker": return (((x / 16) + (y / 16)) % 2 == 0) ? a : b;
            case "stripes": return ((x / 16) % 2 == 0) ? a : b;
            case "grid": return (x % 32 < 2 || y % 32 < 2) ? b : a;
            case "dots":
            {
                float dx = (x % 32) - 16f, dy = (y % 32) - 16f;
                return (dx * dx + dy * dy < 49f) ? b : a;
            }
            case "bricks":
            {
                int row = y / 16;
                int off = (row % 2) * 16;
                bool mortar = (y % 16 < 2) || (((x + off) % 32) < 2);
                if (mortar) return b;
                float v = Mathf.PerlinNoise(x * 0.25f, y * 0.25f) * 0.18f;
                return new Color(Mathf.Clamp01(a.r - v), Mathf.Clamp01(a.g - v), Mathf.Clamp01(a.b - v), 1f);
            }
            case "noise":
            {
                float p = Mathf.PerlinNoise(x * 0.09f + 3.1f, y * 0.09f + 7.7f);
                return Color.Lerp(a, b, p);
            }
            case "gradient": return Color.Lerp(a, b, y / (n - 1f));
            default: return a;
        }
    }

    static Texture2D MakeTexture(string pat, Color a, Color b)
    {
        const string folder = "Assets/JarvisTextures";
        EnsureFolder(folder);
        string path = folder + "/Jarvis_" + pat + "_" + ColorUtility.ToHtmlStringRGB(a) + "_" + ColorUtility.ToHtmlStringRGB(b) + ".png";
        var existing = AssetDatabase.LoadAssetAtPath<Texture2D>(path);
        if (existing != null) return existing;

        const int n = 128;
        var tex = new Texture2D(n, n, TextureFormat.RGBA32, false);
        for (int y = 0; y < n; y++)
            for (int x = 0; x < n; x++)
                tex.SetPixel(x, y, Pixel(pat, x, y, n, a, b));
        tex.Apply();
        File.WriteAllBytes(Path.Combine(Root, path), tex.EncodeToPNG());
        UnityEngine.Object.DestroyImmediate(tex);
        AssetDatabase.ImportAsset(path);
        var imp = AssetImporter.GetAtPath(path) as TextureImporter;
        if (imp != null)
        {
            imp.wrapMode = TextureWrapMode.Repeat;
            imp.SaveAndReimport();
        }
        return AssetDatabase.LoadAssetAtPath<Texture2D>(path);
    }

    static void ApplyTexture(GameObject go, Op o)
    {
        string pat = (o.texture ?? "").Trim().ToLowerInvariant();
        if (pat.Length == 0) return;
        var rend = go.GetComponentInChildren<Renderer>();
        if (rend == null) return;

        Color a = ParseCol(o.color, new Color(0.8f, 0.8f, 0.8f, 1f));
        Color b = ParseCol(o.color2, Dark(a));
        var tex = MakeTexture(pat, a, b);
        if (tex == null) return;

        var sc = go.transform.lossyScale;
        var mf = go.GetComponent<MeshFilter>();
        bool plane = mf != null && mf.sharedMesh != null && mf.sharedMesh.name == "Plane";
        int tx, ty;
        if (o.amount > 0f) { tx = ty = Mathf.Max(1, Mathf.RoundToInt(o.amount)); }
        else if (plane)
        {
            tx = Mathf.Max(1, Mathf.RoundToInt(Mathf.Abs(sc.x) * 5f));
            ty = Mathf.Max(1, Mathf.RoundToInt(Mathf.Abs(sc.z) * 5f));
        }
        else
        {
            tx = Mathf.Max(1, Mathf.RoundToInt(Mathf.Abs(sc.x) / 2f));
            ty = Mathf.Max(1, Mathf.RoundToInt(Mathf.Max(Mathf.Abs(sc.y), Mathf.Abs(sc.z)) / 2f));
        }

        const string folder = "Assets/JarvisMaterials";
        EnsureFolder(folder);
        string path = folder + "/Jarvis_tex_" + pat + "_" + ColorUtility.ToHtmlStringRGB(a) + "_"
                      + ColorUtility.ToHtmlStringRGB(b) + "_" + tx + "x" + ty + ".mat";
        var mat = AssetDatabase.LoadAssetAtPath<Material>(path);
        if (mat == null)
        {
            var baseMat = rend.sharedMaterial;
            if (baseMat != null) mat = new Material(baseMat);
            else
            {
                var sh = Shader.Find("Universal Render Pipeline/Lit");
                if (sh == null) sh = Shader.Find("Standard");
                mat = new Material(sh);
            }
            mat.color = Color.white;
            mat.mainTexture = tex;
            mat.mainTextureScale = new Vector2(tx, ty);
            AssetDatabase.CreateAsset(mat, path);
        }
        foreach (var r in go.GetComponentsInChildren<Renderer>())
        {
            Undo.RecordObject(r, "Jarvis texture");
            r.sharedMaterial = mat;
        }
    }


    static AnimationCurve Ping(float v0, float amt, float dur)
    {
        return new AnimationCurve(new Keyframe(0f, v0), new Keyframe(dur * 0.5f, v0 + amt), new Keyframe(dur, v0));
    }

    static AnimationCurve Swing(float v0, float amt, float dur)
    {
        return new AnimationCurve(new Keyframe(0f, v0), new Keyframe(dur * 0.25f, v0 + amt),
                                  new Keyframe(dur * 0.75f, v0 - amt), new Keyframe(dur, v0));
    }

    static string Animate(GameObject go, Op o)
    {
        string kind = string.IsNullOrEmpty(o.anim) ? "spin" : o.anim.Trim().ToLowerInvariant();
        string ax = string.IsNullOrEmpty(o.axis) ? (kind == "move" ? "x" : (kind == "swing" ? "z" : "y")) : o.axis.Trim().ToLowerInvariant();
        int ai = ax == "x" ? 0 : (ax == "z" ? 2 : 1);
        float dur = o.duration > 0.05f ? o.duration : 2f;
        float amt = o.amount != 0f ? o.amount : (kind == "swing" ? 30f : (kind == "pulse" ? 0.25f : 1f));
        string[] xyz = { "x", "y", "z" };

        var existing = go.GetComponent<Animator>();
        if (existing != null && existing.runtimeAnimatorController != null)
        {
            string ep = AssetDatabase.GetAssetPath(existing.runtimeAnimatorController);
            if (!ep.StartsWith("Assets/JarvisAnimations")) return "hat schon einen eigenen Animator";
        }

        Vector3 p0 = go.transform.localPosition;
        Vector3 r0 = go.transform.localEulerAngles;
        Vector3 s0 = go.transform.localScale;

        var clip = new AnimationClip();
        clip.frameRate = 30f;
        switch (kind)
        {
            case "spin":
                clip.SetCurve("", typeof(Transform), "localEulerAnglesRaw." + xyz[ai],
                              AnimationCurve.Linear(0f, r0[ai], dur, r0[ai] + 360f));
                break;
            case "bob":
                clip.SetCurve("", typeof(Transform), "localPosition.y", Ping(p0.y, amt, dur));
                break;
            case "move":
                clip.SetCurve("", typeof(Transform), "localPosition." + xyz[ai], Ping(p0[ai], amt, dur));
                break;
            case "pulse":
                for (int i = 0; i < 3; i++)
                    clip.SetCurve("", typeof(Transform), "localScale." + xyz[i], Ping(s0[i], s0[i] * amt, dur));
                break;
            case "swing":
                clip.SetCurve("", typeof(Transform), "localEulerAnglesRaw." + xyz[ai], Swing(r0[ai], amt, dur));
                break;
            default:
                return "unbekannte Animation '" + kind + "' (spin, bob, move, pulse, swing)";
        }
        var st = AnimationUtility.GetAnimationClipSettings(clip);
        st.loopTime = true;
        AnimationUtility.SetAnimationClipSettings(clip, st);

        const string folder = "Assets/JarvisAnimations";
        EnsureFolder(folder);
        string safe = Safe(go.name);
        string clipPath = AssetDatabase.GenerateUniqueAssetPath(folder + "/" + safe + "_" + kind + ".anim");
        AssetDatabase.CreateAsset(clip, clipPath);
        string ctrlPath = AssetDatabase.GenerateUniqueAssetPath(folder + "/" + safe + "_" + kind + ".controller");
        var ctrl = AnimatorController.CreateAnimatorControllerAtPath(ctrlPath);
        ctrl.AddMotion(clip);

        var anim = existing;
        if (anim == null) anim = Undo.AddComponent<Animator>(go);
        anim.runtimeAnimatorController = ctrl;
        if (go.GetComponent<Rigidbody>() != null) anim.updateMode = (AnimatorUpdateMode)1;
        AssetDatabase.SaveAssets();
        return null;
    }


    static string InstantiateAsset(Op o)
    {
        if (string.IsNullOrEmpty(o.asset)) return "kein Asset angegeben";
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(o.asset);
        if (prefab == null) return "Asset nicht gefunden (wird evtl. noch importiert): " + o.asset;
        var go = (GameObject)PrefabUtility.InstantiatePrefab(prefab);
        Undo.RegisterCreatedObjectUndo(go, "Jarvis instantiate");
        if (!string.IsNullOrEmpty(o.name)) go.name = Unique(o.name);
        ApplyTransform(go, o);
        if (!string.IsNullOrEmpty(o.color)) SetColor(go, o.color);
        if (o.physics && go.GetComponent<Rigidbody>() == null) go.AddComponent<Rigidbody>();
        ApplyExtras(go, o);
        Selection.activeGameObject = go;
        return null;
    }
}
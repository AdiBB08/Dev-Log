using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using UnityEditor;
using UnityEditor.Animations;
using UnityEngine;

public static partial class JarvisBridge
{
    [Serializable] class AKey { public float t; public float x; public float y; public float z; }
    [Serializable] class ATrack { public string child; public string kind; public List<AKey> keys; }
    [Serializable] class AClip { public bool once; public List<ATrack> tracks; }
    [Serializable] class AState { public string clip; public string param; public string kind; }
    [Serializable] class ACtrl { public List<AState> states; }

    static string ApplyOrganize(Op o)
    {
        string op = (o.op ?? "").ToLowerInvariant();
        switch (op)
        {
            case "organize_assets":
                return OrganizeAssets(o.text != null && o.text.Trim().ToLowerInvariant() == "all");

            case "group":
            {
                if (string.IsNullOrEmpty(o.name) || string.IsNullOrEmpty(o.text)) return "Gruppenname oder Objekte fehlen";
                var parent = FindExact(o.name);
                if (parent == null)
                {
                    parent = new GameObject(o.name);
                    Undo.RegisterCreatedObjectUndo(parent, "Jarvis group");
                }
                int n = 0;
                foreach (var raw in o.text.Split(','))
                {
                    string nm = raw.Trim();
                    if (nm.Length == 0) continue;
                    var g = FindExact(nm);
                    if (g == null || g == parent) continue;
                    if (g.transform.IsChildOf(parent.transform) || parent.transform.IsChildOf(g.transform)) continue;
                    Undo.SetTransformParent(g.transform, parent.transform, "Jarvis group");
                    n++;
                }
                return n == 0 ? "nichts gruppiert (Namen stimmen nicht?)" : null;
            }

            case "rename":
            {
                var g = FindExact(o.name);
                if (g == null) return "Objekt nicht gefunden";
                if (string.IsNullOrEmpty(o.text) || o.text == g.name) return null;
                Undo.RecordObject(g, "Jarvis rename");
                g.name = Unique(o.text);
                return null;
            }

            case "anim_clip":
                return MakeClip(o);

            case "anim_controller":
                return MakeController(o);

            default:
                return ApplyTest(o);
        }
    }


    static readonly string[] KeepFolders =
        { "Editor", "Plugins", "Resources", "StreamingAssets", "Gizmos", "TextMesh Pro", "Samples", "JarvisAnimations", "Standard Assets" };

    static string CategoryOf(string ext)
    {
        switch (ext)
        {
            case ".cs": return "Scripts";
            case ".prefab": return "Prefabs";
            case ".mat": return "Materials";
            case ".unity": return "Scenes";
            case ".anim": case ".controller": case ".overrideController": return "Animations";
            case ".png": case ".jpg": case ".jpeg": case ".tga": case ".psd": case ".bmp": return "Textures";
            case ".fbx": case ".obj": case ".blend": case ".dae": return "Models";
            case ".wav": case ".mp3": case ".ogg": return "Audio";
            case ".shader": case ".shadergraph": return "Shaders";
            case ".ttf": case ".otf": return "Fonts";
            default: return null;
        }
    }

    static string OrganizeAssets(bool all)
    {
        if (EditorApplication.isPlaying) return "Erst das Spiel stoppen";
        var report = new StringBuilder();
        int moved = 0;
        var files = new List<string>();
        string assets = Path.Combine(Root, "Assets");
        foreach (var f in Directory.GetFiles(assets, "*", all ? SearchOption.AllDirectories : SearchOption.TopDirectoryOnly))
            files.Add("Assets/" + f.Substring(assets.Length).TrimStart('\\', '/').Replace("\\", "/"));

        foreach (var p in files)
        {
            string ext = Path.GetExtension(p).ToLowerInvariant();
            if (ext == ".meta") continue;
            string cat = CategoryOf(ext);
            if (cat == null) continue;
            string file = Path.GetFileName(p);
            if (file.StartsWith("JarvisBridge")) continue;
            string[] parts = p.Split('/');
            bool skip = false;
            for (int i = 1; i < parts.Length - 1; i++)
            {
                if (Array.IndexOf(KeepFolders, parts[i]) >= 0 || parts[i] == cat) { skip = true; break; }
            }
            if (skip) continue;
            string dir = "Assets/" + cat;
            EnsureFolder(dir);
            string dest = dir + "/" + file;
            if (File.Exists(Path.Combine(Root, dest))) { report.AppendLine("UEBERSPRUNGEN (gibt es schon): " + p); continue; }
            string err = AssetDatabase.MoveAsset(p, dest);
            if (string.IsNullOrEmpty(err)) { moved++; report.AppendLine("VERSCHOBEN: " + p + " -> " + dest); }
            else report.AppendLine("FEHLER: " + p + ": " + err);
        }
        AssetDatabase.SaveAssets();
        AssetDatabase.Refresh();
        Write("organize.txt", "BEWEGT: " + moved + "\n" + report);
        return null;
    }


    static Transform FindChildDeep(Transform root, string name)
    {
        foreach (var t in root.GetComponentsInChildren<Transform>(true))
            if (t.name == name) return t;
        return null;
    }

    static string AnimFolder(GameObject go)
    {
        EnsureFolder("Assets/Animations");
        string f = "Assets/Animations/" + Safe(go.name);
        EnsureFolder(f);
        return f;
    }

    static string MakeClip(Op o)
    {
        var go = Find(o.name);
        if (go == null) return "Objekt nicht gefunden";
        AClip spec;
        try { spec = JsonUtility.FromJson<AClip>(o.props ?? ""); } catch { spec = null; }
        if (spec == null || spec.tracks == null || spec.tracks.Count == 0) return "props.tracks fehlt";

        var clip = new AnimationClip();
        clip.frameRate = 30f;
        string[] axes = { "x", "y", "z" };
        int curves = 0;
        foreach (var tr in spec.tracks)
        {
            if (tr == null || tr.keys == null || tr.keys.Count < 2) continue;
            Transform t = string.IsNullOrEmpty(tr.child) ? go.transform : FindChildDeep(go.transform, tr.child);
            if (t == null) continue;
            string path = AnimationUtility.CalculateTransformPath(t, go.transform);
            string kind = string.IsNullOrEmpty(tr.kind) ? "pos" : tr.kind.ToLowerInvariant();
            string prefix = kind == "rot" ? "localEulerAnglesRaw." : (kind == "scale" ? "localScale." : "localPosition.");
            Vector3 b = kind == "rot" ? t.localEulerAngles : (kind == "scale" ? t.localScale : t.localPosition);
            for (int a = 0; a < 3; a++)
            {
                var curve = new AnimationCurve();
                foreach (var k in tr.keys)
                {
                    float d = a == 0 ? k.x : (a == 1 ? k.y : k.z);
                    float v = kind == "scale" ? b[a] * d : b[a] + d;
                    curve.AddKey(new Keyframe(k.t, v));
                }
                for (int i = 0; i < curve.length; i++) curve.SmoothTangents(i, 0f);
                clip.SetCurve(path, typeof(Transform), prefix + axes[a], curve);
                curves++;
            }
        }
        if (curves == 0) return "keine gueltige Spur (child-Namen oder keys pruefen)";

        var st = AnimationUtility.GetAnimationClipSettings(clip);
        st.loopTime = !spec.once;
        AnimationUtility.SetAnimationClipSettings(clip, st);

        string folder = AnimFolder(go);
        string cname = Safe(string.IsNullOrEmpty(o.text) ? "Clip" : o.text);
        string clipPath = folder + "/" + cname + ".anim";
        var old = AssetDatabase.LoadAssetAtPath<AnimationClip>(clipPath);
        if (old != null) AssetDatabase.DeleteAsset(clipPath);
        clip.name = cname;
        AssetDatabase.CreateAsset(clip, clipPath);
        AssetDatabase.SaveAssets();
        return null;
    }

    static string MakeController(Op o)
    {
        var go = Find(o.name);
        if (go == null) return "Objekt nicht gefunden";
        ACtrl spec;
        try { spec = JsonUtility.FromJson<ACtrl>(o.props ?? ""); } catch { spec = null; }
        string folder = AnimFolder(go);
        Func<string, AnimationClip> load = n => AssetDatabase.LoadAssetAtPath<AnimationClip>(folder + "/" + Safe(n) + ".anim");

        string defName = string.IsNullOrEmpty(o.text) ? "Idle" : o.text;
        var defClip = load(defName);

        string ctrlPath = folder + "/" + Safe(go.name) + ".controller";
        if (AssetDatabase.LoadAssetAtPath<AnimatorController>(ctrlPath) != null) AssetDatabase.DeleteAsset(ctrlPath);
        var ctrl = AnimatorController.CreateAnimatorControllerAtPath(ctrlPath);
        var sm = ctrl.layers[0].stateMachine;
        var def = sm.AddState(defName);
        def.motion = defClip;
        sm.defaultState = def;

        var missing = new List<string>();
        if (spec != null && spec.states != null)
        {
            foreach (var s in spec.states)
            {
                if (s == null || string.IsNullOrEmpty(s.clip)) continue;
                var clip = load(s.clip);
                if (clip == null) { missing.Add(s.clip); continue; }
                string param = string.IsNullOrEmpty(s.param) ? s.clip : s.param;
                bool trig = (s.kind ?? "bool").ToLowerInvariant() == "trigger";
                ctrl.AddParameter(param, trig ? AnimatorControllerParameterType.Trigger : AnimatorControllerParameterType.Bool);
                var st = sm.AddState(s.clip);
                st.motion = clip;
                if (trig)
                {
                    var t1 = sm.AddAnyStateTransition(st);
                    t1.hasExitTime = false; t1.duration = 0.05f;
                    t1.AddCondition(AnimatorConditionMode.If, 0, param);
                    var t2 = st.AddTransition(def);
                    t2.hasExitTime = true; t2.exitTime = 0.95f; t2.duration = 0.1f;
                }
                else
                {
                    var t1 = def.AddTransition(st);
                    t1.hasExitTime = false; t1.duration = 0.1f;
                    t1.AddCondition(AnimatorConditionMode.If, 0, param);
                    var t2 = st.AddTransition(def);
                    t2.hasExitTime = false; t2.duration = 0.1f;
                    t2.AddCondition(AnimatorConditionMode.IfNot, 0, param);
                }
            }
        }

        var anim = go.GetComponent<Animator>();
        if (anim == null) anim = Undo.AddComponent<Animator>(go);
        anim.runtimeAnimatorController = ctrl;
        if (go.GetComponent<Rigidbody>() != null) anim.updateMode = (AnimatorUpdateMode)1;
        AssetDatabase.SaveAssets();
        if (defClip == null) missing.Add(defName);
        return missing.Count > 0 ? "Clips fehlen (erst anim_clip): " + string.Join(", ", missing.ToArray()) : null;
    }
}
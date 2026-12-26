using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using UnityEditor;
using UnityEditor.Compilation;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

[InitializeOnLoad]
public static partial class JarvisBridge
{
    [Serializable]
    public class Op
    {
        public string op;
        public string type;
        public string name;
        public string parent;
        public float[] pos;
        public float[] rot;
        public float[] scale;
        public string color;
        public string component;
        public bool physics;
        public long since;
        public string color2;
        public string texture;
        public string tag;
        public string anim;
        public string axis;
        public string asset;
        public string props;
        public float amount;
        public float duration;
        public bool trigger;
        public bool kinematic;
        public string path;
        public string field;
        public string target;
        public string text;
    }

    [Serializable]
    public class Batch
    {
        public Op[] ops;
    }

    static readonly string Root = Path.GetDirectoryName(Application.dataPath);
    static readonly string Dir = Path.Combine(Root, "JarvisBridge");
    static readonly object Lock = new object();

    static double nextTick, nextBeat, lastSnap;
    static bool sceneDirty = true;
    static List<Op> pending = new List<Op>();
    static Dictionary<string, string> alias = new Dictionary<string, string>();

    static JarvisBridge()
    {
        try { Directory.CreateDirectory(Dir); } catch { }
        try
        {
            string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            File.WriteAllText(Path.Combine(home, ".jarvis_unity.txt"), Root);
        }
        catch { }

        string js = SessionState.GetString("JarvisPending", "");
        if (!string.IsNullOrEmpty(js))
        {
            try
            {
                var b = JsonUtility.FromJson<Batch>(js);
                if (b != null && b.ops != null) pending.AddRange(b.ops);
            }
            catch { }
        }

        EditorApplication.update += Tick;
        EditorApplication.hierarchyChanged += () => sceneDirty = true;
        Application.logMessageReceived += OnLog;
        CompilationPipeline.assemblyCompilationFinished += OnCompiled;
        CompilationPipeline.compilationStarted += o =>
        {
            DeleteFile("runtime_log.txt");
            Write("sig_compile_start.txt", DateTimeOffset.UtcNow.ToUnixTimeSeconds().ToString());
        };
        CompilationPipeline.compilationFinished += o =>
            Write("sig_compile_done.txt", DateTimeOffset.UtcNow.ToUnixTimeSeconds().ToString());
        EditorApplication.playModeStateChanged += s =>
        {
            if (s == PlayModeStateChange.ExitingEditMode) DeleteFile("runtime_log.txt");
            sceneDirty = true;
        };
    }


    static void Tick()
    {
        double now = EditorApplication.timeSinceStartup;
        if (now < nextTick) return;
        nextTick = now + 0.4;

        if (now > nextBeat)
        {
            nextBeat = now + 2;
            Write("alive.txt", DateTimeOffset.UtcNow.ToUnixTimeSeconds().ToString());
        }

        string cmd = Path.Combine(Dir, "command.json");
        if (File.Exists(cmd))
        {
            string json;
            try
            {
                json = File.ReadAllText(cmd);
                File.Delete(cmd);
            }
            catch { return; }
            Handle(json);
        }

        RetryPending();

        if (now > lastSnap + (sceneDirty ? 1.0 : 3.0)) WriteScene();
    }


    static void Handle(string json)
    {
        Batch b;
        try { b = JsonUtility.FromJson<Batch>(json); }
        catch (Exception e)
        {
            Write("result.txt", "FEHLER: JSON ungueltig: " + e.Message);
            return;
        }
        if (b == null || b.ops == null || b.ops.Length == 0)
        {
            Write("result.txt", "FEHLER: keine Aktionen");
            return;
        }

        alias.Clear();
        Undo.IncrementCurrentGroup();
        int grp = Undo.GetCurrentGroup();
        var sb = new StringBuilder();
        int ok = 0, total = 0;

        foreach (var o in b.ops)
        {
            total++;
            try
            {
                string r = Apply(o, true);
                if (r == null) ok++;
                else if (r.StartsWith("WARTET")) { ok++; sb.AppendLine(r); }
                else sb.AppendLine(o.op + " " + o.name + ": " + r);
            }
            catch (Exception e)
            {
                sb.AppendLine(o.op + " " + o.name + ": " + e.Message);
            }
        }

        Undo.SetCurrentGroupName("Jarvis");
        Undo.CollapseUndoOperations(grp);
        if (!EditorApplication.isPlaying) EditorSceneManager.MarkSceneDirty(SceneManager.GetActiveScene());
        sceneDirty = true;
        Write("result.txt", "Aktionen: " + ok + "/" + total + "\n" + sb);
    }

    static string Apply(Op o, bool queueIfMissing)
    {
        string op = (o.op ?? "").ToLowerInvariant();
        switch (op)
        {
            case "create":
                Create(o);
                return null;

            case "set":
            {
                var go = Find(o.name);
                if (go == null) return "Objekt nicht gefunden";
                Undo.RecordObject(go.transform, "Jarvis set");
                ApplyTransform(go, o);
                if (!string.IsNullOrEmpty(o.color)) SetColor(go, o.color);
                if (o.physics && go.GetComponent<Rigidbody>() == null) Undo.AddComponent<Rigidbody>(go);
                ApplyExtras(go, o);
                return null;
            }

            case "delete":
            {
                var go = Find(o.name);
                if (go == null) return "Objekt nicht gefunden";
                Undo.DestroyObjectImmediate(go);
                return null;
            }

            case "add_component":
            {
                var ty = ResolveType(o.component);
                if (ty == null)
                {
                    if (queueIfMissing)
                    {
                        o.since = DateTimeOffset.UtcNow.ToUnixTimeSeconds();
                        pending.Add(o);
                        SavePending();
                        return "WARTET auf Kompilierung: " + o.component;
                    }
                    return "Komponente nicht gefunden: " + o.component;
                }
                var go = Find(o.name);
                if (go == null) return "Objekt nicht gefunden: " + o.name;
                var comp = go.GetComponent(ty);
                if (comp == null) comp = Undo.AddComponent(go, ty);
                ApplyProps(comp, o.props);
                return null;
            }

            case "play":
                EditorApplication.isPlaying = true;
                return null;

            case "stop":
                EditorApplication.isPlaying = false;
                return null;

            case "save":
                EditorSceneManager.SaveOpenScenes();
                return null;

            default:
                return ApplyExtra(o);
        }
    }

    static GameObject Create(Op o)
    {
        string t = (o.type ?? "empty").Trim().ToLowerInvariant();
        GameObject go;
        switch (t)
        {
            case "cube": go = GameObject.CreatePrimitive(PrimitiveType.Cube); break;
            case "sphere": go = GameObject.CreatePrimitive(PrimitiveType.Sphere); break;
            case "capsule": go = GameObject.CreatePrimitive(PrimitiveType.Capsule); break;
            case "cylinder": go = GameObject.CreatePrimitive(PrimitiveType.Cylinder); break;
            case "plane": go = GameObject.CreatePrimitive(PrimitiveType.Plane); break;
            case "quad": go = GameObject.CreatePrimitive(PrimitiveType.Quad); break;
            case "pointlight":
            case "light": go = MakeLight(LightType.Point); break;
            case "spotlight": go = MakeLight(LightType.Spot); break;
            case "directionallight": go = MakeLight(LightType.Directional); break;
            case "camera":
                go = new GameObject();
                go.AddComponent<Camera>();
                break;
            default: go = new GameObject(); break;
        }

        Undo.RegisterCreatedObjectUndo(go, "Jarvis create");

        string req = string.IsNullOrEmpty(o.name) ? (o.type ?? "Objekt") : o.name;
        string unique = Unique(req);
        go.name = unique;
        alias[req] = unique;

        if (!string.IsNullOrEmpty(o.parent))
        {
            var p = Find(o.parent);
            if (p != null) go.transform.SetParent(p.transform, true);
        }

        ApplyTransform(go, o);
        if (!string.IsNullOrEmpty(o.color)) SetColor(go, o.color);
        if (o.physics) go.AddComponent<Rigidbody>();
        ApplyExtras(go, o);
        Selection.activeGameObject = go;
        return go;
    }

    static GameObject MakeLight(LightType lt)
    {
        var go = new GameObject();
        var l = go.AddComponent<Light>();
        l.type = lt;
        if (lt != LightType.Directional)
        {
            l.range = 12f;
            l.intensity = 2f;
        }
        return go;
    }

    static bool Ok3(float[] a) { return a != null && a.Length == 3; }

    static void ApplyTransform(GameObject go, Op o)
    {
        var tr = go.transform;
        if (Ok3(o.pos)) tr.position = new Vector3(o.pos[0], o.pos[1], o.pos[2]);
        if (Ok3(o.rot)) tr.eulerAngles = new Vector3(o.rot[0], o.rot[1], o.rot[2]);
        if (Ok3(o.scale)) tr.localScale = new Vector3(o.scale[0], o.scale[1], o.scale[2]);
    }


    static void SetColor(GameObject go, string hex)
    {
        Color c;
        string s = hex.Trim();
        if (!ColorUtility.TryParseHtmlString(s, out c) && !ColorUtility.TryParseHtmlString("#" + s, out c))
            return;

        var light = go.GetComponent<Light>();
        if (light != null) light.color = c;

        foreach (var r in go.GetComponentsInChildren<Renderer>())
        {
            Undo.RecordObject(r, "Jarvis color");
            r.sharedMaterial = GetMat(r, c);
        }
    }

    static Material GetMat(Renderer r, Color c)
    {
        const string folder = "Assets/JarvisMaterials";
        if (!AssetDatabase.IsValidFolder(folder)) AssetDatabase.CreateFolder("Assets", "JarvisMaterials");
        string path = folder + "/Jarvis_" + ColorUtility.ToHtmlStringRGBA(c) + ".mat";
        var mat = AssetDatabase.LoadAssetAtPath<Material>(path);
        if (mat == null)
        {
            var baseMat = r.sharedMaterial;
            mat = baseMat != null ? new Material(baseMat) : new Material(Shader.Find("Standard"));
            mat.color = c;
            AssetDatabase.CreateAsset(mat, path);
        }
        return mat;
    }


    static GameObject FindExact(string name)
    {
        foreach (var go in Resources.FindObjectsOfTypeAll<GameObject>())
        {
            if (EditorUtility.IsPersistent(go) || !go.scene.IsValid()) continue;
            if (string.Equals(go.name, name, StringComparison.OrdinalIgnoreCase)) return go;
        }
        return null;
    }

    static GameObject Find(string name)
    {
        if (string.IsNullOrEmpty(name)) return null;
        string a;
        if (alias.TryGetValue(name, out a)) name = a;

        var hit = FindExact(name);
        if (hit != null) return hit;

        string low = name.ToLowerInvariant();
        foreach (var go in Resources.FindObjectsOfTypeAll<GameObject>())
        {
            if (EditorUtility.IsPersistent(go) || !go.scene.IsValid()) continue;
            if (go.name.ToLowerInvariant().Contains(low)) return go;
        }
        return null;
    }

    static string Unique(string name)
    {
        if (FindExact(name) == null) return name;
        for (int i = 2; ; i++)
        {
            string c = name + "_" + i;
            if (FindExact(c) == null) return c;
        }
    }

    static Type ResolveType(string name)
    {
        if (string.IsNullOrEmpty(name)) return null;
        var asms = AppDomain.CurrentDomain.GetAssemblies();
        foreach (var a in asms)
        {
            Type t = null;
            try { t = a.GetType(name) ?? a.GetType("UnityEngine." + name); } catch { }
            if (t != null && typeof(Component).IsAssignableFrom(t)) return t;
        }
        foreach (var a in asms)
        {
            if (!a.GetName().Name.StartsWith("Assembly-CSharp")) continue;
            Type[] types;
            try { types = a.GetTypes(); }
            catch (System.Reflection.ReflectionTypeLoadException e) { types = e.Types; }
            foreach (var t in types)
                if (t != null && t.Name == name && typeof(Component).IsAssignableFrom(t)) return t;
        }
        return null;
    }


    static void SavePending()
    {
        try { SessionState.SetString("JarvisPending", JsonUtility.ToJson(new Batch { ops = pending.ToArray() })); }
        catch { }
    }

    static void RetryPending()
    {
        if (pending.Count == 0 || EditorApplication.isCompiling || EditorApplication.isUpdating) return;
        long now = DateTimeOffset.UtcNow.ToUnixTimeSeconds();
        var sb = new StringBuilder();
        bool changed = false;
        alias.Clear();

        for (int i = pending.Count - 1; i >= 0; i--)
        {
            var o = pending[i];
            string r;
            try { r = Apply(o, false); }
            catch (Exception e) { r = e.Message; }

            if (r == null)
            {
                pending.RemoveAt(i);
                changed = true;
                sb.AppendLine("Angehaengt: " + o.component + " -> " + o.name);
            }
            else if (now - o.since > 120)
            {
                pending.RemoveAt(i);
                changed = true;
                sb.AppendLine("Aufgegeben: " + o.component + " an " + o.name + ": " + r);
            }
        }

        if (changed)
        {
            SavePending();
            if (!EditorApplication.isPlaying) EditorSceneManager.MarkSceneDirty(SceneManager.GetActiveScene());
            sceneDirty = true;
            Write("result_late.txt", sb.ToString());
        }
    }


    static void WriteScene()
    {
        sceneDirty = false;
        lastSnap = EditorApplication.timeSinceStartup;
        try
        {
            var sc = SceneManager.GetActiveScene();
            var sb = new StringBuilder();
            sb.AppendLine("Szene: " + sc.name + (EditorApplication.isPlaying ? "  (PLAY-MODUS laeuft)" : "  (Editor)"));

            var sel = new List<string>();
            foreach (var g in Selection.gameObjects) sel.Add(g.name);
            sb.AppendLine("Ausgewaehlt: " + (sel.Count > 0 ? string.Join(", ", sel.ToArray()) : "nichts"));

            int[] n = { 0 };
            foreach (var r in sc.GetRootGameObjects()) Dump(r.transform, 0, sb, n);
            if (n[0] > 300) sb.AppendLine("... (gekuerzt)");
            Write("scene.txt", sb.ToString());
        }
        catch { }
    }

    static string F(float f) { return f.ToString("0.##", CultureInfo.InvariantCulture); }

    static void Dump(Transform t, int depth, StringBuilder sb, int[] n)
    {
        if (n[0]++ > 300) return;
        var p = t.position;
        var s = t.localScale;
        var comps = new List<string>();
        foreach (var c in t.GetComponents<Component>())
            if (c != null && !(c is Transform)) comps.Add(c.GetType().Name);

        sb.AppendLine(new string(' ', depth * 2) + t.name
            + " pos=(" + F(p.x) + "," + F(p.y) + "," + F(p.z) + ")"
            + " scale=(" + F(s.x) + "," + F(s.y) + "," + F(s.z) + ")"
            + (comps.Count > 0 ? " [" + string.Join(",", comps.ToArray()) + "]" : ""));

        foreach (Transform c in t) Dump(c, depth + 1, sb, n);
    }


    static void OnCompiled(string assemblyPath, CompilerMessage[] messages)
    {
        try
        {
            var sb = new StringBuilder();
            foreach (var m in messages)
                if (m.type == CompilerMessageType.Error)
                    sb.AppendLine(m.file + "(" + m.line + "," + m.column + "): " + m.message.Replace("\n", " "));

            string name = "compile_" + Path.GetFileNameWithoutExtension(assemblyPath) + ".txt";
            if (sb.Length > 0) Write(name, sb.ToString());
            else DeleteFile(name);
        }
        catch { }
    }

    static void OnLog(string msg, string stack, LogType type)
    {
        if (probing && type == LogType.Warning && probeWarn.Count < 15)
        {
            string w = msg.Replace("\n", " ");
            if (w.Length > 200) w = w.Substring(0, 200);
            if (!probeWarn.Contains(w)) probeWarn.Add(w);
        }
        if (type == LogType.Log || type == LogType.Warning) return;
        try
        {
            lock (Lock)
            {
                string f = Path.Combine(Dir, "runtime_log.txt");
                if (File.Exists(f) && new FileInfo(f).Length > 60000) File.Delete(f);

                var sb = new StringBuilder();
                sb.AppendLine(DateTime.Now.ToString("HH:mm:ss") + " [" + type + "] " + msg.Replace("\n", " "));
                if (!string.IsNullOrEmpty(stack))
                {
                    int n = 0;
                    foreach (var l in stack.Split('\n'))
                    {
                        if (l.Contains("Assets/"))
                        {
                            sb.AppendLine("    " + l.Trim());
                            if (++n >= 3) break;
                        }
                    }
                }
                File.AppendAllText(f, sb.ToString());
            }
        }
        catch { }
    }


    static void Write(string name, string text)
    {
        try
        {
            Directory.CreateDirectory(Dir);
            File.WriteAllText(Path.Combine(Dir, name), text);
        }
        catch { }
    }

    static void DeleteFile(string name)
    {
        try
        {
            string f = Path.Combine(Dir, name);
            if (File.Exists(f)) File.Delete(f);
        }
        catch { }
    }
}
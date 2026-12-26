using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

public static partial class JarvisBridge
{
    static string AssetPath(string p, string ext)
    {
        if (string.IsNullOrEmpty(p)) return null;
        p = p.Replace("\\", "/").Trim();
        if (!p.StartsWith("Assets/")) p = "Assets/" + p.TrimStart('/');
        if (!p.EndsWith(ext)) p += ext;
        string dir = Path.GetDirectoryName(p).Replace("\\", "/");
        if (!Directory.Exists(Path.Combine(Root, dir))) Directory.CreateDirectory(Path.Combine(Root, dir));
        AssetDatabase.Refresh();
        return p;
    }

    static bool probing;
    static Dictionary<int, Vector3> probeStart = new Dictionary<int, Vector3>();
    static List<string> probeWarn = new List<string>();

    static string Probe(bool withMotion)
    {
        var sb = new StringBuilder();
        var moved = new List<string>();
        var fell = new List<string>();
        int missing = 0, objs = 0;
        foreach (var g in Resources.FindObjectsOfTypeAll<GameObject>())
        {
            if (EditorUtility.IsPersistent(g) || !g.scene.IsValid()) continue;
            objs++;
            missing += GameObjectUtility.GetMonoBehavioursWithMissingScriptCount(g);
            if (withMotion)
            {
                Vector3 p0;
                if (probeStart.TryGetValue(g.GetInstanceID(), out p0)
                    && Vector3.Distance(p0, g.transform.position) > 0.05f && moved.Count < 15)
                    moved.Add(g.name);
                if (g.transform.position.y < -30f && fell.Count < 10) fell.Add(g.name);
            }
            foreach (var mb in g.GetComponents<MonoBehaviour>())
            {
                if (mb == null) continue;
                var t = mb.GetType();
                if (t.Namespace != null && (t.Namespace.StartsWith("UnityEngine") || t.Namespace.StartsWith("UnityEditor")
                    || t.Namespace.StartsWith("TMPro") || t.Namespace.StartsWith("Unity"))) continue;
                var so = new SerializedObject(mb);
                var it = so.GetIterator();
                bool enter = true;
                while (it.NextVisible(enter))
                {
                    enter = false;
                    if (it.propertyType == SerializedPropertyType.ObjectReference && it.name != "m_Script"
                        && it.objectReferenceValue == null)
                        sb.AppendLine("LEER: Feld '" + it.name + "' von " + t.Name + " an '" + g.name + "' (keine Referenz gesetzt, evtl. optional)");
                }
            }
        }
        if (missing > 0) sb.AppendLine("PROBLEM: " + missing + " Komponente(n) mit fehlendem Skript");
        foreach (var f in fell) sb.AppendLine("PROBLEM: '" + f + "' ist aus der Welt gefallen (y < -30), Boden/Collider fehlt?");
        if (Camera.allCamerasCount == 0 && withMotion) sb.AppendLine("PROBLEM: keine aktive Kamera");
        foreach (var w in probeWarn) sb.AppendLine("WARNUNG: " + w);
        if (withMotion) sb.AppendLine("BEWEGT: " + (moved.Count > 0 ? string.Join(", ", moved.ToArray()) : "nichts"));
        sb.AppendLine("OBJEKTE: " + objs);
        return sb.ToString();
    }

    static string ApplyAgent(Op o)
    {
        string op = (o.op ?? "").ToLowerInvariant();
        switch (op)
        {
            case "new_scene":
            {
                if (EditorApplication.isPlaying) return "Erst das Spiel stoppen";
                var sc = EditorSceneManager.NewScene(NewSceneSetup.DefaultGameObjects, NewSceneMode.Single);
                if (!string.IsNullOrEmpty(o.path))
                {
                    string p = AssetPath(o.path, ".unity");
                    if (!EditorSceneManager.SaveScene(sc, p)) return "Szene konnte nicht gespeichert werden: " + p;
                }
                sceneDirty = true;
                return null;
            }

            case "open_scene":
            {
                if (EditorApplication.isPlaying) return "Erst das Spiel stoppen";
                string p = AssetPath(o.path, ".unity");
                if (p == null || !File.Exists(Path.Combine(Root, p))) return "Szene nicht gefunden: " + o.path;
                EditorSceneManager.OpenScene(p, OpenSceneMode.Single);
                sceneDirty = true;
                return null;
            }

            case "save_scene_as":
            {
                string p = AssetPath(o.path, ".unity");
                if (p == null) return "Pfad fehlt";
                return EditorSceneManager.SaveScene(UnityEngine.SceneManagement.SceneManager.GetActiveScene(), p)
                    ? null : "Szene konnte nicht gespeichert werden";
            }

            case "prefab":
            {
                var go = Find(o.name);
                if (go == null) return "Objekt nicht gefunden";
                string p = AssetPath(string.IsNullOrEmpty(o.path) ? "Prefabs/" + go.name : o.path, ".prefab");
                bool okp;
                PrefabUtility.SaveAsPrefabAssetAndConnect(go, p, InteractionMode.AutomatedAction, out okp);
                return okp ? null : "Prefab konnte nicht gespeichert werden";
            }

            case "link":
            {
                var go = Find(o.name);
                if (go == null) return "Objekt nicht gefunden: " + o.name;
                var ty = ResolveType(o.component);
                if (ty == null) return "Komponente nicht gefunden: " + o.component;
                var comp = go.GetComponent(ty);
                if (comp == null) return "Komponente nicht am Objekt: " + o.component;
                var so = new SerializedObject(comp);
                var prop = so.FindProperty(o.field);
                if (prop == null) return "Feld nicht gefunden: " + o.field;
                if (prop.propertyType != SerializedPropertyType.ObjectReference) return "Feld ist keine Referenz: " + o.field;

                UnityEngine.Object val = null;
                GameObject tg = null;
                if (!string.IsNullOrEmpty(o.target) && o.target.StartsWith("Assets/"))
                    val = AssetDatabase.LoadAssetAtPath<UnityEngine.Object>(o.target);
                else
                {
                    tg = Find(o.target);
                    if (tg == null) return "Ziel nicht gefunden: " + o.target;
                    val = tg;
                }
                if (val == null) return "Ziel nicht gefunden: " + o.target;

                prop.objectReferenceValue = val;
                if (prop.objectReferenceValue == null && tg != null)
                {
                    foreach (var c in tg.GetComponents<Component>())
                    {
                        prop.objectReferenceValue = c;
                        if (prop.objectReferenceValue != null) break;
                    }
                }
                if (prop.objectReferenceValue == null) return "Typ passt nicht: " + o.field + " <- " + o.target;
                so.ApplyModifiedProperties();
                return null;
            }

            case "layer":
            {
                var go = Find(o.name);
                if (go == null) return "Objekt nicht gefunden";
                int l = LayerMask.NameToLayer(o.text);
                if (l < 0) return "Layer nicht vorhanden: " + o.text;
                Undo.RecordObject(go, "Jarvis layer");
                go.layer = l;
                return null;
            }

            case "select":
            {
                var go = Find(o.name);
                if (go == null) return "Objekt nicht gefunden";
                Selection.activeGameObject = go;
                return null;
            }

            case "delete_asset":
            {
                if (string.IsNullOrEmpty(o.path) || !o.path.Replace("\\", "/").StartsWith("Assets/")) return "Pfad muss mit Assets/ beginnen";
                return AssetDatabase.DeleteAsset(o.path.Replace("\\", "/")) ? null : "Asset nicht gefunden: " + o.path;
            }

            case "probe_start":
            {
                probeStart.Clear();
                probeWarn.Clear();
                probing = true;
                foreach (var g in Resources.FindObjectsOfTypeAll<GameObject>())
                    if (!EditorUtility.IsPersistent(g) && g.scene.IsValid())
                        probeStart[g.GetInstanceID()] = g.transform.position;
                return null;
            }

            case "probe_end":
            case "check":
            {
                string rep = Probe(op == "probe_end");
                probing = false;
                Write("probe.txt", rep);
                return null;
            }

            case "clear_log":
                DeleteFile("runtime_log.txt");
                return null;

            case "screenshot":
            {
                Camera cam = null;
                var g = string.IsNullOrEmpty(o.name) ? null : Find(o.name);
                if (g != null) cam = g.GetComponent<Camera>();
                if (cam == null) cam = Camera.main;
                if (cam == null)
                    foreach (var c in Resources.FindObjectsOfTypeAll<Camera>())
                        if (!EditorUtility.IsPersistent(c) && c.gameObject.scene.IsValid()) { cam = c; break; }
                if (cam == null) return "Keine Kamera in der Szene";
                const int W = 960, H = 540;
                var rt = new RenderTexture(W, H, 24);
                var oldT = cam.targetTexture;
                var oldA = RenderTexture.active;
                try
                {
                    cam.targetTexture = rt;
                    cam.Render();
                    RenderTexture.active = rt;
                    var tex = new Texture2D(W, H, TextureFormat.RGB24, false);
                    tex.ReadPixels(new Rect(0, 0, W, H), 0, 0);
                    tex.Apply();
                    Directory.CreateDirectory(Dir);
                    File.WriteAllBytes(Path.Combine(Dir, "screenshot.png"), tex.EncodeToPNG());
                    UnityEngine.Object.DestroyImmediate(tex);
                }
                finally
                {
                    cam.targetTexture = oldT;
                    RenderTexture.active = oldA;
                    UnityEngine.Object.DestroyImmediate(rt);
                }
                return null;
            }

            default:
                return ApplyOrganize(o);
        }
    }
}
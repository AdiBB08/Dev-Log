using System;
using System.Collections.Generic;
using System.Globalization;
using System.Reflection;
using System.Text;
using UnityEditor;
using UnityEngine;

public static partial class JarvisBridge
{
    static string ApplyTest(Op o)
    {
        string op = (o.op ?? "").ToLowerInvariant();
        switch (op)
        {
            case "t_snapshot":
                Write("snap.txt", Snapshot(o.text));
                return null;
            case "t_set":
                return TestSet(o);
            case "t_invoke":
                return TestInvoke(o);
            default:
                return "unbekannte Aktion '" + o.op + "'";
        }
    }

    static bool UnityNs(Type t)
    {
        return t.Namespace != null && (t.Namespace.StartsWith("UnityEngine") || t.Namespace.StartsWith("UnityEditor")
            || t.Namespace.StartsWith("TMPro") || t.Namespace.StartsWith("Unity"));
    }

    static bool WorldBounds(GameObject g, out Bounds b)
    {
        b = new Bounds(g.transform.position, Vector3.zero);
        bool any = false;
        foreach (var r in g.GetComponentsInChildren<Renderer>())
        {
            if (!(r is MeshRenderer) && !(r is SkinnedMeshRenderer) && !(r is SpriteRenderer)) continue;
            if (!any) { b = r.bounds; any = true; } else b.Encapsulate(r.bounds);
        }
        if (!any)
            foreach (var c in g.GetComponentsInChildren<Collider>())
            {
                if (!any) { b = c.bounds; any = true; } else b.Encapsulate(c.bounds);
            }
        return any;
    }

    static string V3(Vector3 v) { return "(" + F(v.x) + "," + F(v.y) + "," + F(v.z) + ")"; }

    static string Snapshot(string names)
    {
        var sb = new StringBuilder();
        sb.AppendLine("PLAY: " + (EditorApplication.isPlaying ? "ja" : "nein") + "  t=" + F(Time.time));
        var all = new List<GameObject>();
        foreach (var g in Resources.FindObjectsOfTypeAll<GameObject>())
            if (!EditorUtility.IsPersistent(g) && g.scene.IsValid()) all.Add(g);
        sb.AppendLine("OBJEKTE GESAMT: " + all.Count);

        var wanted = new List<string>();
        if (!string.IsNullOrEmpty(names))
            foreach (var n in names.Split(',')) { if (n.Trim().Length > 0) wanted.Add(n.Trim()); }
        if (wanted.Count == 0)
            foreach (var g in all) { if (g.transform.parent == null && wanted.Count < 30) wanted.Add(g.name); }

        foreach (var n in wanted)
        {
            var hits = new List<GameObject>();
            foreach (var g in all)
                if (g.name.Equals(n, StringComparison.OrdinalIgnoreCase)
                    || g.name.StartsWith(n, StringComparison.OrdinalIgnoreCase)) hits.Add(g);
            sb.AppendLine("ANZAHL " + n + ": " + hits.Count);
            for (int i = 0; i < hits.Count && i < 4; i++) sb.AppendLine("  " + Describe(hits[i]));
        }
        return sb.ToString();
    }

    static string Describe(GameObject g)
    {
        var sb = new StringBuilder();
        sb.Append(g.name + " pos=" + V3(g.transform.position) + " aktiv=" + g.activeInHierarchy);
        Bounds b;
        if (WorldBounds(g, out b))
        {
            sb.Append(" groesse=" + V3(b.size));
            var hits = Physics.RaycastAll(new Vector3(b.center.x, b.min.y + 0.05f, b.center.z), Vector3.down, 200f);
            float best = float.MaxValue;
            foreach (var h in hits)
            {
                if (h.collider.transform.IsChildOf(g.transform)) continue;
                if (h.distance < best) best = h.distance;
            }
            if (best < float.MaxValue) sb.Append(" bodenabstand=" + F(best - 0.05f));
            else sb.Append(" bodenabstand=kein_boden");
        }
        if (!string.IsNullOrEmpty(g.tag) && g.tag != "Untagged") sb.Append(" tag=" + g.tag);
        foreach (var mb in g.GetComponents<MonoBehaviour>())
        {
            if (mb == null) continue;
            var t = mb.GetType();
            if (UnityNs(t)) continue;
            var vals = new List<string>();
            foreach (var f in t.GetFields(BindingFlags.Public | BindingFlags.Instance))
            {
                if (vals.Count >= 8) break;
                var ft = f.FieldType;
                if (ft == typeof(float) || ft == typeof(int) || ft == typeof(bool) || ft == typeof(string) || ft == typeof(Vector3))
                {
                    object v = null;
                    try { v = f.GetValue(mb); } catch { }
                    vals.Add(f.Name + "=" + (v is float ? F((float)v) : (v is Vector3 ? V3((Vector3)v) : Convert.ToString(v, CultureInfo.InvariantCulture))));
                }
            }
            sb.Append(" | " + t.Name + "{" + string.Join(",", vals.ToArray()) + "}");
        }
        return sb.ToString();
    }

    static object ParseVal(Type t, string s)
    {
        s = (s ?? "").Trim();
        if (t == typeof(float)) return float.Parse(s, CultureInfo.InvariantCulture);
        if (t == typeof(int)) return (int)Math.Round(float.Parse(s, CultureInfo.InvariantCulture));
        if (t == typeof(bool)) return s.ToLowerInvariant() == "true" || s == "1";
        if (t == typeof(string)) return s;
        if (t == typeof(Vector3))
        {
            var p = s.Trim('(', ')').Split(',');
            return new Vector3(float.Parse(p[0], CultureInfo.InvariantCulture), float.Parse(p[1], CultureInfo.InvariantCulture),
                               float.Parse(p[2], CultureInfo.InvariantCulture));
        }
        throw new Exception("Typ " + t.Name + " nicht unterstuetzt");
    }

    static string TestSet(Op o)
    {
        var go = Find(o.name);
        if (go == null) return "Objekt nicht gefunden: " + o.name;
        try
        {
            if (string.IsNullOrEmpty(o.component))
            {
                string f = (o.field ?? "").ToLowerInvariant();
                if (f == "position" || f == "pos") { go.transform.position = (Vector3)ParseVal(typeof(Vector3), o.text); return null; }
                return "component fehlt";
            }
            var ty = ResolveType(o.component);
            if (ty == null) return "Komponente nicht gefunden: " + o.component;
            var c = go.GetComponent(ty);
            if (c == null) return "Komponente nicht am Objekt: " + o.component;
            const BindingFlags bf = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
            var fi = ty.GetField(o.field ?? "", bf);
            if (fi != null) { fi.SetValue(c, ParseVal(fi.FieldType, o.text)); return null; }
            var pi = ty.GetProperty(o.field ?? "", bf);
            if (pi != null && pi.CanWrite) { pi.SetValue(c, ParseVal(pi.PropertyType, o.text), null); return null; }
            return "Feld nicht gefunden: " + o.field;
        }
        catch (Exception e) { return "set fehlgeschlagen: " + e.Message; }
    }

    static string TestInvoke(Op o)
    {
        var go = Find(o.name);
        if (go == null) return "Objekt nicht gefunden: " + o.name;
        var ty = ResolveType(o.component);
        if (ty == null) return "Komponente nicht gefunden: " + o.component;
        var c = go.GetComponent(ty);
        if (c == null) return "Komponente nicht am Objekt: " + o.component;
        var m = ty.GetMethod(o.field ?? "", BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
        if (m == null) return "Methode nicht gefunden: " + o.field;
        try
        {
            var ps = m.GetParameters();
            object[] args = ps.Length == 0 ? new object[0] : (ps.Length == 1 ? new object[] { ParseVal(ps[0].ParameterType, o.text) } : null);
            if (args == null) return "Methode hat mehr als ein Argument";
            m.Invoke(c, args);
            return null;
        }
        catch (TargetInvocationException e) { return "Methode warf: " + (e.InnerException != null ? e.InnerException.Message : e.Message); }
        catch (Exception e) { return "Aufruf fehlgeschlagen: " + e.Message; }
    }
}

using System;
using System.Collections.Generic;
using System.Text;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

public static partial class JarvisBridge
{

    static bool TerrainHeightAt(Vector3 p, out float y)
    {
        foreach (var t in Terrain.activeTerrains)
        {
            if (t == null || t.terrainData == null) continue;
            Vector3 o = t.transform.position, s = t.terrainData.size;
            if (p.x >= o.x && p.x <= o.x + s.x && p.z >= o.z && p.z <= o.z + s.z)
            {
                y = t.SampleHeight(p) + o.y;
                return true;
            }
        }
        y = 0f;
        return false;
    }

    static bool ObjBounds(GameObject go, out Bounds b)
    {
        b = new Bounds(go.transform.position, Vector3.zero);
        bool any = false;
        foreach (var r in go.GetComponentsInChildren<Renderer>())
        {
            if (!any) { b = r.bounds; any = true; } else b.Encapsulate(r.bounds);
        }
        if (!any)
            foreach (var c in go.GetComponentsInChildren<Collider>())
            {
                if (!any) { b = c.bounds; any = true; } else b.Encapsulate(c.bounds);
            }
        return any;
    }

    static void AutoLift(GameObject go, Op o)
    {
        try
        {
            if (Terrain.activeTerrains.Length == 0 || !Ok3(o.pos)) return;
            if (go.GetComponent<Light>() != null || go.GetComponent<Camera>() != null || go.GetComponent<Terrain>() != null) return;
            float h;
            if (!TerrainHeightAt(go.transform.position, out h)) return;
            Bounds b;
            float bottom = ObjBounds(go, out b) ? b.min.y : go.transform.position.y;
            if (ObjBounds(go, out b) && (b.size.x > 40f || b.size.z > 40f)) return;
            if (bottom < h - 0.01f) go.transform.position += Vector3.up * (h - bottom);
        }
        catch (Exception) { }
    }

    static string SnapToGround(GameObject go)
    {
        Bounds b;
        float bottom = ObjBounds(go, out b) ? b.min.y : go.transform.position.y;
        Vector3 p = go.transform.position;
        float h;
        if (TerrainHeightAt(p, out h))
        {
            Undo.RecordObject(go.transform, "Jarvis snap");
            go.transform.position += Vector3.up * (h - bottom);
            return null;
        }
        Physics.SyncTransforms();
        var hits = Physics.RaycastAll(new Vector3(p.x, bottom + 100f, p.z), Vector3.down, 300f);
        Array.Sort(hits, (a, c) => a.distance.CompareTo(c.distance));
        foreach (var hit in hits)
        {
            if (hit.transform.IsChildOf(go.transform)) continue;
            Undo.RecordObject(go.transform, "Jarvis snap");
            go.transform.position += Vector3.up * (hit.point.y - bottom);
            return null;
        }
        return "kein Boden unter '" + go.name + "' gefunden";
    }


    static void WriteEnvironment(StringBuilder sb)
    {
        try
        {
            string rp = GraphicsSettings.currentRenderPipeline != null
                ? GraphicsSettings.currentRenderPipeline.GetType().Name : "Built-in";
            sb.AppendLine("UMGEBUNG: Render-Pipeline=" + rp);

            var all = new List<GameObject>();
            foreach (var g in Resources.FindObjectsOfTypeAll<GameObject>())
                if (!EditorUtility.IsPersistent(g) && g.scene.IsValid() && g.activeInHierarchy) all.Add(g);

            bool any = false;
            Bounds sb2 = new Bounds();
            int cnt = 0;
            foreach (var g in all)
            {
                if (cnt++ > 600) break;
                var r = g.GetComponent<Renderer>();
                if (r == null || g.GetComponent<Terrain>() != null) continue;
                if (!any) { sb2 = r.bounds; any = true; } else sb2.Encapsulate(r.bounds);
            }
            if (any)
                sb.AppendLine("  Ausdehnung der Objekte: Mitte=(" + F(sb2.center.x) + "," + F(sb2.center.y) + "," + F(sb2.center.z)
                              + ") Groesse=(" + F(sb2.size.x) + "," + F(sb2.size.y) + "," + F(sb2.size.z) + ")");

            foreach (var t in Terrain.activeTerrains)
            {
                if (t == null || t.terrainData == null) continue;
                Vector3 o = t.transform.position, s = t.terrainData.size;
                const int N = 24;
                float[,] hs = new float[N + 1, N + 1];
                float mn = float.MaxValue, mx = float.MinValue;
                for (int zi = 0; zi <= N; zi++)
                    for (int xi = 0; xi <= N; xi++)
                    {
                        float y = t.SampleHeight(new Vector3(o.x + s.x * xi / N, 0f, o.z + s.z * zi / N)) + o.y;
                        hs[xi, zi] = y;
                        mn = Mathf.Min(mn, y);
                        mx = Mathf.Max(mx, y);
                    }
                float dx = s.x / N, dz = s.z / N, maxSlope = 0f, bestScore = float.MaxValue;
                int bx = N / 2, bz = N / 2;
                for (int zi = 1; zi < N; zi++)
                    for (int xi = 1; xi < N; xi++)
                    {
                        float sx = Mathf.Abs(hs[xi + 1, zi] - hs[xi - 1, zi]) / (2f * dx);
                        float sz = Mathf.Abs(hs[xi, zi + 1] - hs[xi, zi - 1]) / (2f * dz);
                        float slope = Mathf.Atan(Mathf.Sqrt(sx * sx + sz * sz)) * Mathf.Rad2Deg;
                        maxSlope = Mathf.Max(maxSlope, slope);
                        float cx = (xi - N / 2f) / N, cz = (zi - N / 2f) / N;
                        float score = slope + 20f * Mathf.Sqrt(cx * cx + cz * cz);
                        if (score < bestScore) { bestScore = score; bx = xi; bz = zi; }
                    }
                sb.AppendLine("  TERRAIN '" + t.name + "': Ursprung=(" + F(o.x) + "," + F(o.y) + "," + F(o.z) + ") Groesse=("
                              + F(s.x) + "," + F(s.y) + "," + F(s.z) + ") Bodenhoehe y=" + F(mn) + ".." + F(mx)
                              + " steilste Stelle ~" + F(maxSlope) + " Grad");
                sb.AppendLine("    Flache Stelle zum Bauen/Spawnen: x=" + F(o.x + dx * bx) + " z=" + F(o.z + dz * bz)
                              + " y=" + F(hs[bx, bz]) + "  (Objekte immer auf Bodenhoehe setzen, 'snap' nutzen)");
                var row = new StringBuilder("    Hoehenraster 5x5 (z von klein nach gross, x von klein nach gross): ");
                for (int zi = 0; zi < 5; zi++)
                {
                    row.Append(zi == 0 ? "" : " / ");
                    for (int xi = 0; xi < 5; xi++) row.Append(F(hs[xi * N / 4, zi * N / 4])).Append(xi < 4 ? "," : "");
                }
                sb.AppendLine(row.ToString());
            }

            int shown = 0;
            foreach (var g in all)
            {
                var cc = g.GetComponent<CharacterController>();
                if (cc != null && shown++ < 6)
                {
                    float gy;
                    string gr = TerrainHeightAt(g.transform.position, out gy) ? " Boden darunter y=" + F(gy) : "";
                    sb.AppendLine("  CHARACTER-CONTROLLER '" + g.name + "': Hoehe=" + F(cc.height) + " Radius=" + F(cc.radius)
                                  + " Schritthoehe=" + F(cc.stepOffset) + " Steigungslimit=" + F(cc.slopeLimit) + gr);
                }
            }
            shown = 0;
            foreach (var g in all)
            {
                var cam = g.GetComponent<Camera>();
                if (cam != null && shown++ < 3)
                    sb.AppendLine("  KAMERA '" + g.name + "': pos=(" + F(g.transform.position.x) + "," + F(g.transform.position.y) + ","
                                  + F(g.transform.position.z) + ") blickt nach (" + F(g.transform.forward.x) + "," + F(g.transform.forward.y) + ","
                                  + F(g.transform.forward.z) + ")");
            }
        }
        catch (Exception) { }
    }


    static string ApplyWelt(Op o)
    {
        string op = (o.op ?? "").ToLowerInvariant();
        switch (op)
        {
            case "snap":
            {
                var go = Find(o.name);
                if (go == null) return "Objekt nicht gefunden: " + o.name;
                if (Ok3(o.pos))
                {
                    Undo.RecordObject(go.transform, "Jarvis snap");
                    var p = go.transform.position;
                    go.transform.position = new Vector3(o.pos[0], p.y, o.pos[2]);
                }
                return SnapToGround(go);
            }

            case "character":
            {
                var go = Find(o.name);
                if (go == null) return "Objekt nicht gefunden: " + o.name;
                Bounds b;
                bool has = ObjBounds(go, out b);
                float h = has ? Mathf.Max(0.5f, b.size.y) : 2f;
                float r = has ? Mathf.Max(0.15f, Mathf.Min(b.size.x, b.size.z) * 0.5f) : 0.4f;
                Vector3 centerWorld = has ? b.center : go.transform.position + Vector3.up;

                foreach (var c in go.GetComponents<Collider>())
                    if (!(c is CharacterController)) Undo.DestroyObjectImmediate(c);
                var rb = go.GetComponent<Rigidbody>();
                if (rb != null) Undo.DestroyObjectImmediate(rb);

                var cc = go.GetComponent<CharacterController>();
                if (cc == null) cc = Undo.AddComponent<CharacterController>(go);
                Vector3 ls = go.transform.lossyScale;
                float sy = Mathf.Max(0.0001f, Mathf.Abs(ls.y));
                float sxz = Mathf.Max(0.0001f, Mathf.Max(Mathf.Abs(ls.x), Mathf.Abs(ls.z)));
                cc.height = h / sy;
                cc.radius = Mathf.Min(r / sxz, cc.height * 0.5f - 0.01f);
                cc.center = go.transform.InverseTransformPoint(centerWorld);
                cc.slopeLimit = 50f;
                cc.stepOffset = Mathf.Min(0.4f, cc.height * 0.3f);
                return SnapToGround(go);
            }

            case "terrain":
            {
                string req = string.IsNullOrEmpty(o.name) ? "Terrain" : o.name;
                float w = Ok3(o.scale) ? Mathf.Max(10f, o.scale[0]) : 100f;
                float hmax = Ok3(o.scale) ? Mathf.Max(1f, o.scale[1]) : 12f;
                float l = Ok3(o.scale) ? Mathf.Max(10f, o.scale[2]) : 100f;
                float amount = o.amount > 0f ? Mathf.Clamp01(o.amount) : 0.5f;
                string kind = string.IsNullOrEmpty(o.text) ? "hills" : o.text.Trim().ToLowerInvariant();
                Vector3 center = Ok3(o.pos) ? new Vector3(o.pos[0], o.pos[1], o.pos[2]) : Vector3.zero;

                const int R = 129;
                var heights = new float[R, R];
                float seed = UnityEngine.Random.Range(0f, 100f);
                for (int z = 0; z < R; z++)
                    for (int x = 0; x < R; x++)
                    {
                        float fx = x / (R - 1f), fz = z / (R - 1f);
                        float n = Mathf.PerlinNoise(seed + fx * 3f, seed + fz * 3f) * 0.6f
                                + Mathf.PerlinNoise(seed + fx * 7f, seed + fz * 7f) * 0.3f
                                + Mathf.PerlinNoise(seed + fx * 15f, seed + fz * 15f) * 0.1f;
                        float v;
                        switch (kind)
                        {
                            case "flat": v = n * 0.05f; break;
                            case "mountains": v = Mathf.Pow(n, 2.2f) * 2.0f; break;
                            case "valley": v = Mathf.Abs(n - 0.5f) * 1.6f; break;
                            default: v = n * 0.8f; break;
                        }
                        float dxm = (fx - 0.5f) * w, dzm = (fz - 0.5f) * l;
                        float d = Mathf.Sqrt(dxm * dxm + dzm * dzm);
                        float flat = Mathf.SmoothStep(0f, 1f, Mathf.InverseLerp(6f, 22f, d));
                        heights[z, x] = Mathf.Clamp01(v * amount * flat);
                    }

                var td = new TerrainData();
                td.heightmapResolution = R;
                td.size = new Vector3(w, hmax, l);
                td.SetHeights(0, 0, heights);

                EnsureFolder("Assets/JarvisTerrain");
                string path = AssetDatabase.GenerateUniqueAssetPath("Assets/JarvisTerrain/" + Safe(req) + ".asset");
                AssetDatabase.CreateAsset(td, path);

                Color a = ParseCol(o.color, new Color(0.30f, 0.48f, 0.20f, 1f));
                Color b2 = ParseCol(o.color2, Dark(a));
                var tex = MakeTexture("noise", a, b2);
                if (tex != null)
                {
                    var layer = new TerrainLayer();
                    layer.diffuseTexture = tex;
                    layer.tileSize = new Vector2(8f, 8f);
                    string lp = AssetDatabase.GenerateUniqueAssetPath("Assets/JarvisTerrain/" + Safe(req) + "_layer.terrainlayer");
                    AssetDatabase.CreateAsset(layer, lp);
                    td.terrainLayers = new[] { layer };
                }

                var go = Terrain.CreateTerrainGameObject(td);
                Undo.RegisterCreatedObjectUndo(go, "Jarvis terrain");
                string unique = Unique(req);
                go.name = unique;
                alias[req] = unique;
                go.transform.position = center - new Vector3(w * 0.5f, 0f, l * 0.5f);
                AssetDatabase.SaveAssets();
                Selection.activeGameObject = go;
                return null;
            }

            default:
                return "unbekannte Aktion '" + o.op + "'";
        }
    }
}

import numpy as np
import matplotlib.pyplot as plt
import keyboard
import time
import socket
import _thread

# --- 1. Netzwerk Setup (Terminal-Abfrage statt komplexer Buttons) ---
print("="*40)
print("     3D RAYCASTER MULTIPLAYER HORROR")
print("="*40)
choice = input("Möchtest du Hosten (h) oder Beitreten (j)? ").strip().lower()

PORT = 55555
soc = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

# Globale Variablen für die Position des jeweils anderen Spielers
remote_x, remote_y, remote_rot = -999.0, -999.0, 0.0
is_connected = False

def network_thread_host():
    global remote_x, remote_y, remote_rot, is_connected
    # Holt die eigene lokale IP-Adresse im Netzwerk
    hostname = socket.gethostname()
    local_ip = socket.gethostbyname(hostname)
    print(f"\n[SERVER] Starte Server... Deine IP ist: {local_ip}")
    print("[SERVER] Warte auf Mitspieler...")
    
    soc.bind(('0.0.0.0', PORT))
    soc.listen(1)
    conn, addr = soc.accept()
    print(f"[SERVER] Mitspieler verbunden von: {addr}")
    is_connected = True
    
    while True:
        try:
            # Sende eigene Position, empfange gegnerische Position
            data = f"{posx},{posy},{rot}".encode()
            conn.send(data)
            reply = conn.recv(64).decode()
            if not reply: break
            rx, ry, rr = reply.split(',')
            remote_x, remote_y, remote_rot = float(rx), float(ry), float(rr)
            time.sleep(0.01)
        except:
            break
    print("[SERVER] Verbindung verloren.")
    is_connected = False

def network_thread_client(server_ip):
    global remote_x, remote_y, remote_rot, is_connected
    print(f"\n[CLIENT] Verbinde mit {server_ip}...")
    try:
        soc.connect((server_ip, PORT))
        print("[CLIENT] Erfolgreich verbunden!")
        is_connected = True
    except Exception as e:
        print(f"[CLIENT] Verbindung fehlgeschlagen: {e}")
        return

    while True:
        try:
            reply = soc.recv(64).decode()
            if not reply: break
            rx, ry, rr = reply.split(',')
            remote_x, remote_y, remote_rot = float(rx), float(ry), float(rr)
            
            data = f"{posx},{posy},{rot}".encode()
            soc.send(data)
            time.sleep(0.01)
        except:
            break
    print("[CLIENT] Verbindung verloren.")
    is_connected = False

# Thread starten basierend auf der Auswahl
if choice == 'h':
    posx, posy = 1.5, 1.5  # Host startet links oben
    _thread.start_new_thread(network_thread_host, ())
else:
    server_ip = input("Gib die IP-Adresse des Hosts ein: ").strip()
    posx, posy = 2.5, 2.5  # Client startet leicht versetzt, um sich nicht zu blockieren
    _thread.start_new_thread(network_thread_client, (server_ip,))

# --- 2. Spiel-Konstanten & Welt-Generator ---
SEED = 12345  

def get_tile(x, y):
    ix, iy = int(x), int(y)
    if abs(ix) <= 3 and abs(iy) <= 3:
        return 0  # Spawn-Bereich freihalten
    if ix % 4 == 0 and iy % 4 == 0:
        return 0
    safe_seed = hash((ix, iy, SEED)) % (2**32)
    np.random.seed(safe_seed)
    return 1 if np.random.rand() < 0.30 else 0

# Variablen
rot = np.pi / 4
fov = np.deg2rad(60)   
num_rays = 80          
player_radius = 0.25
other_player_radius = 0.3  # Größe des anderen Spielers in der 3D-Ansicht

# Monster (wird im Koop etwas schneller, jagt den Host)
monster_x, monster_y = 6.5, 6.5  
monster_speed = 1.9

# Überlebens-Systeme
battery = 100.0        
stamina = 100.0        
base_move_speed = 2.8
rot_speed = 2.5

# --- 3. Matplotlib Setup ---
plt.ion()
fig, ax = plt.subplots(figsize=(9, 5))
ax.axis('off')
ax.set_xlim(0, num_rays)
ax.set_ylim(-1.5, 1.5)

ax.fill_between([0, num_rays], 0, 1.5, color='#020205', zorder=1)
ax.fill_between([0, num_rays], -1.5, 0, color='#111111', zorder=1)

ui_text = ax.text(2, 1.3, "Warte auf Netzwerk...", color='white', fontsize=12, fontweight='bold', zorder=3)
fig.tight_layout()

lines = [ax.vlines(i, 0, 0, lw=12.0, colors='blue', zorder=2) for i in range(num_rays)]

def update_line_widths(event=None):
    try:
        bbox = fig.get_window_extent()
        dynamic_lw = (bbox.width / num_rays) * 1.5
        for line in lines: line.set_linewidth(dynamic_lw)
    except Exception: pass

fig.canvas.mpl_connect('resize_event', update_line_widths)
plt.pause(0.1)
update_line_widths()

last_time = time.time()

while True:
    current_time = time.time()
    dt = current_time - last_time
    last_time = current_time
    if dt > 0.1: dt = 0.1  

    if keyboard.is_pressed('esc'):
        break

    # Taschenlampe & Sprint Logic
    flashlight_on = True
    if keyboard.is_pressed('f') or battery <= 0: flashlight_on = False  
    if flashlight_on and battery > 0: battery -= 2.0 * dt  

    move_speed = base_move_speed
    if keyboard.is_pressed('shift') and stamina > 5:
        if keyboard.is_pressed('w') or keyboard.is_pressed('s'):
            move_speed = base_move_speed * 1.8
            stamina -= 25.0 * dt
    else:
        if stamina < 100.0: stamina += 15.0 * dt  

    # Steuerung
    cos_rot = np.cos(rot)
    sin_rot = np.sin(rot)
    dx, dy = 0, 0
    if keyboard.is_pressed('w'):
        dx += cos_rot * move_speed * dt
        dy += sin_rot * move_speed * dt
    if keyboard.is_pressed('s'):
        dx -= cos_rot * move_speed * dt
        dy -= sin_rot * move_speed * dt
    if keyboard.is_pressed('a'): rot -= rot_speed * dt
    if keyboard.is_pressed('d'): rot += rot_speed * dt

    if get_tile(posx + (player_radius if dx > 0 else -player_radius), posy) == 0: posx += dx
    if get_tile(posx, posy + (player_radius if dy > 0 else -player_radius)) == 0: posy += dy

    # Monster KI (Verfolgt den Spieler, der näher dran ist)
    d_host = np.hypot(posx - monster_x, posy - monster_y)
    d_client = np.hypot(remote_x - monster_x, remote_y - monster_y)
    target_x, target_y = (posx, posy) if d_host < d_client else (remote_x, remote_y)
    
    m_dx = target_x - monster_x
    m_dy = target_y - monster_y
    m_dist = np.hypot(m_dx, m_dy)
    
    if m_dist < 0.4 and (d_host < 0.4 or (is_connected and d_client < 0.4)):
        print("\n" + "="*40 + "\n   GAME OVER - JEMAND WURDE GEFANGEN!\n" + "="*40 + "\n")
        break
        
    if m_dist > 0:
        monster_x += (m_dx / m_dist) * monster_speed * dt
        monster_y += (m_dy / m_dist) * monster_speed * dt

    # --- 4. Raycasting Engine (Wände, Monster UND Mitspieler) ---
    angles = rot + np.linspace(-fov/2, fov/2, num_rays)
    
    status_str = f"BATTERY: {int(battery)}% | STAMINA: {int(stamina)}%"
    if not is_connected: status_str += " | [SINGLEPLAYER/OFFLINE]"
    ui_text.set_text(status_str)

    for i in range(num_rays):
        ray_angle = angles[i]
        c, s = 0.02 * np.cos(ray_angle), 0.02 * np.sin(ray_angle)
        x, y = posx, posy
        n = 0
        
        hit_type = 0  # 0 = Wand, 1 = Monster, 2 = Mitspieler
        hit_offset = 0.0
        
        while n < 400:  
            x += c
            y += s
            n += 1
            
            # 1. Prüfe Kollision mit dem Monster
            dist_to_m = np.hypot(x - monster_x, y - monster_y)
            if dist_to_m < 0.35:
                hit_type = 1
                hit_offset = dist_to_m / 0.35
                break  
                
            # 2. Prüfe Kollision mit dem anderen Spieler (falls verbunden)
            if is_connected:
                dist_to_p = np.hypot(x - remote_x, y - remote_y)
                if dist_to_p < other_player_radius:
                    hit_type = 2
                    hit_offset = dist_to_p / other_player_radius
                    break
                    
            # 3. Prüfe Kollision mit normalen Wänden
            if get_tile(x, y) != 0:
                break
                
        true_dist = 0.02 * n
        dist_corrected = true_dist * np.cos(ray_angle - rot)
        h = 1.0 / (dist_corrected + 0.0001)
        if h > 1.5: h = 1.5

        # Taschenlampe
        if flashlight_on:
            distance_falloff = 1.0 / (1.0 + 0.1 * true_dist + 0.12 * (true_dist ** 2))
            cone_filter = np.cos(ray_angle - rot) ** 6
            brightness = max(0.04, min(1.0, distance_falloff * cone_filter * 1.5))
        else:
            brightness = 0.04  

        # Farben rendern
        if hit_type == 1:  # Monster (Rot mit leuchtenden Augen)
            if hit_offset > 0.5:
                h = h * 0.7
                wall_color = (brightness * 0.7, 0.0, 0.0)
            else:
                h = h * 0.95
                wall_color = (1.0, 0.0, 0.0) if hit_offset < 0.18 else (brightness * 1.0, 0.0, 0.0)
        elif hit_type == 2:  # Mitspieler (Wird als grüne Silhouette dargestellt)
            if hit_offset > 0.5: h = h * 0.7  # Arme/Schultern für den Mitspieler
            wall_color = (0.0, brightness * 0.9, 0.0)
        else:  # Normale Wände (Blau)
            wall_color = (0.0, 0.0, brightness) 
        
        new_segments = np.array([[[i, -h], [i, h]]])
        lines[i].set_segments(new_segments)
        lines[i].set_color(wall_color)

    fig.canvas.draw_idle()
    fig.canvas.flush_events()
    time.sleep(0.001)

plt.close()

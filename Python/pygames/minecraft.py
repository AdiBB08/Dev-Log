from ursina import *
from ursina.prefabs.first_person_controller import FirstPersonController
import random
import math
import time

app = Ursina()
window.title = 'Minecraft Optimized AI Spawner'
window.borderless = False
window.exit_button.visible = True
window.fps_counter.enabled = True

# ---------------- Spieler ----------------
player = FirstPersonController(
    mouse_sensitivity=Vec2(50,50),
    position=(0,5,0)
)
player.walk_speed = 5
player.sprint_speed = 10
player.speed = player.walk_speed
player.health = 5

# ---------------- UI Herzen ----------------
hearts = []
def create_hearts():
    for i in range(player.health):
        heart = Entity(
            model='quad',
            texture='heart.png',
            scale=(0.08,0.08),
            position=Vec3(-0.8 + i*0.09, -0.45, 0),
            parent=camera.ui
        )
        hearts.append(heart)
create_hearts()

def update_health_ui():
    for i,h in enumerate(hearts):
        h.enabled = i < player.health

# ---------------- Welt ----------------
Sky()
CHUNK_SIZE = 16
RENDER_DISTANCE = 6  # Sichtweite für Blöcke & Gegner
chunks = {}
boxes = []

last_player_chunk = None
def spawn_chunk(cx,cz):
    if (cx,cz) in chunks: return
    chunk_blocks = []
    for x in range(CHUNK_SIZE):
        for z in range(CHUNK_SIZE):
            wx,wz = cx*CHUNK_SIZE + x, cz*CHUNK_SIZE + z
            dist_to_player = math.sqrt((wx - player.x)**2 + (wz - player.z)**2)
            collider_type = 'box' if dist_to_player <= RENDER_DISTANCE else None
            b = Entity(
                model='cube',
                texture='grass.png',
                position=(wx,0,wz),
                origin_y=0.5,
                parent=scene,
                collider=collider_type,
                enabled=dist_to_player <= RENDER_DISTANCE
            )
            boxes.append(b)
            chunk_blocks.append(b)
    chunks[(cx,cz)] = chunk_blocks

def update_chunks():
    global last_player_chunk
    cx, cz = int(player.x // CHUNK_SIZE), int(player.z // CHUNK_SIZE)
    if last_player_chunk != (cx,cz):
        for dx in range(-1,2):
            for dz in range(-1,2):
                spawn_chunk(cx+dx, cz+dz)
        last_player_chunk = (cx,cz)
    # Sichtbarkeit + Collider für Blöcke
    for b in boxes:
        dist = math.sqrt((b.x - player.x)**2 + (b.z - player.z)**2)
        b.enabled = dist <= RENDER_DISTANCE
        b.collider = 'box' if dist <= RENDER_DISTANCE else None

# ---------------- Gegner ----------------
class Enemy(Entity):
    def __init__(self,target,**kwargs):
        super().__init__(
            model='cube',
            color=color.red,
            scale=(1,2,1),
            origin_y=-0.5,
            collider='box',
            **kwargs
        )
        self.target = target
        self.health = 5
        self.speed = 2
        self.last_hit = time.time()

    def update(self):
        # Gegner nur aktiv wenn innerhalb Render Distance
        dist_to_player = math.sqrt((self.x - player.x)**2 + (self.z - player.z)**2)
        if dist_to_player > RENDER_DISTANCE:
            self.enabled = False
            return
        else:
            self.enabled = True

        # Bewegung direkt auf Spieler
        dir = self.target.position - self.position
        dir.y = 0
        dist = dir.length()
        if dist == 0:
            return
        self.rotation_y = math.degrees(math.atan2(dir.x,dir.z))
        if dist > 0.5:
            self.position += dir.normalized() * time.dt * self.speed

        # Spieler Schaden
        if dist < 1.5 and time.time() - self.last_hit >= 1:
            player.health -= 1
            update_health_ui()
            self.last_hit = time.time()
            if player.health <= 0:
                print("Game Over!")
                application.quit()

    def take_damage(self,amt):
        self.health -= amt
        self.color = color.yellow
        invoke(setattr,self,'color',color.red,delay=0.2)
        if self.health <= 0:
            destroy(self)

# ---------------- Gegner Liste ----------------
enemies = []

# ---------------- Gegner spawnen ----------------
def spawn_enemy_near_player():
    # Zufällige Position in 5-10 Einheiten um Spieler
    angle = random.uniform(0, math.pi*2)
    radius = random.uniform(5,10)
    x = player.x + math.cos(angle)*radius
    z = player.z + math.sin(angle)*radius
    e = Enemy(target=player, position=(x,0,z))
    enemies.append(e)

# Zufälliges Spawnen alle 20-60 Sekunden
def enemy_spawner():
    # nur max 10 Gegner gleichzeitig
    if len(enemies) < 10:
        spawn_enemy_near_player()
    delay = random.uniform(20,60)
    invoke(enemy_spawner, delay=delay)

enemy_spawner()  # Start Spawner

# ---------------- Steuerung ----------------
def input(key):
    if key == 'shift': player.speed = player.sprint_speed
    if key == 'shift up': player.speed = player.walk_speed

    # Gegner schlagen
    if key == 'left mouse down':
        hit = raycast(camera.world_position,camera.forward,distance=10)
        if hit.hit and isinstance(hit.entity,Enemy):
            hit.entity.take_damage(1)

    # Block abbauen
    if key == 'right mouse down':
        hit = raycast(camera.world_position,camera.forward,distance=10)
        if hit.hit and hit.entity in boxes:
            boxes.remove(hit.entity)
            destroy(hit.entity)

    # Block setzen
    if key == 'e':
        hit = raycast(camera.world_position,camera.forward,distance=10)
        if hit.hit and hit.entity in boxes:
            b = Entity(
                model='cube',
                texture='grass.png',
                position=hit.entity.position + hit.normal,
                origin_y=0.5,
                parent=scene,
                collider='box' if math.sqrt((hit.entity.position.x-player.x)**2 + (hit.entity.position.z-player.z)**2) <= RENDER_DISTANCE else None
            )
            boxes.append(b)

# ---------------- Update ----------------
def update():
    update_chunks()

app.run()

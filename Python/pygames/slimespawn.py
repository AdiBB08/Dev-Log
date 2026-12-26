import pygame
import random
import shelve
import genbgandplayer

slimes = []
slime_img = None

def init_slimes():
    global slime_img, slimes
    slimes.clear()
    path = genbgandplayer.resource_path("slime.png")
    slime_img = pygame.transform.scale(pygame.image.load(path).convert_alpha(), (80, 80))

    try:
        with shelve.open(genbgandplayer.current_save) as db:
            if "slime_positions" in db:
                for pos in db["slime_positions"]:
                    slimes.append(pygame.Rect(pos[0], pos[1], 80, 80))
    except: pass

def save_slimes():
    try:
        with shelve.open(genbgandplayer.current_save) as db:
            db["slime_positions"] = [(s.x, s.y) for s in slimes]
    except: pass

def spawn_slime_near_player():
    if genbgandplayer.player:
        x = genbgandplayer.player.centerx + random.randint(-600, 600)
        y = genbgandplayer.player.centery + random.randint(-600, 600)
        slimes.append(pygame.Rect(x, y, 80, 80))

def move_slimes():
    for slime in slimes:
        dx = genbgandplayer.player.centerx - slime.centerx
        dy = genbgandplayer.player.centery - slime.centery
        dist = (dx**2 + dy**2)**0.5
        if dist > 10:
            slime.x += int(dx / dist * 2)
            slime.y += int(dy / dist * 2)


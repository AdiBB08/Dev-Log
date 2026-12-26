import time
import random 
import pygame
from RpgBgdraw import Bgdraw
import RpgInventory
import Rpgsavenload as sl
import RpgInventory

sl.load_game_data()  

pygame.init()

WIDTH = 1200
HEIGHT = 800
SCREEN_WIDTH = 800
SCREEN_HEIGHT = 600
screen = pygame.display.set_mode((WIDTH, HEIGHT))
pygame.display.set_caption("RPG")
bg_manager = Bgdraw(screen, map_withd_tiles=100, map_height_tiles=100, tile_sitze=128)

def load_all_buttons():
    Sbutton = pygame.Rect(int(WIDTH/2 - 100), int(HEIGHT/2 - 50), 200, 100)
    arrowright = pygame.image.load("arrow to the right.png").convert_alpha()
    arrowright = pygame.transform.scale(arrowright, (100, 100))
    arrowright_rect = arrowright.get_rect(topleft=(100, 50))
    arrowright_rect2 = arrowright.get_rect(topleft=(WIDTH - 100, 50))
    arrowleft = pygame.image.load("arrow to the left.png").convert_alpha()
    arrowleft = pygame.transform.scale(arrowleft,(100, 100))
    arrowleft_rect = arrowleft.get_rect(topleft=(0, 50))
    arrowleft_rect2 = arrowleft.get_rect(topleft=(WIDTH - 200, 50))
    checkmark = pygame.image.load("checkmark.png").convert_alpha()
    checkmark = pygame.transform.scale(checkmark, (300, 300))
    checkmark_rect = checkmark.get_rect(topleft=(WIDTH/2 + 250, HEIGHT- 250))
    return Sbutton, arrowright, arrowright_rect, arrowright_rect2, arrowleft, arrowleft_rect, arrowleft_rect2, checkmark, checkmark_rect




Sbutton, arrowright, arrowright_rect, arrowright_rect2, arrowleft, arrowleft_rect, arrowleft_rect2, checkmark, checkmark_rect = load_all_buttons()
font = pygame.font.Font(None, 32)
start = False
mouse_pos = pygame.mouse.get_pos()

skin_type = sl.live_game_data["player_tile2"]
cloth_type = sl.live_game_data["player_tile1"]
BG = 1

camera_x = sl.live_game_data["camera_x"]
camera_y = sl.live_game_data["camera_y"]
camera_speed = 5

def load_bgs():
    if BG == 1:
        BGSkinscreen = pygame.image.load("BGskinscreen.png")
    return pygame.transform.scale(BGSkinscreen, (WIDTH, HEIGHT))
BG = load_bgs()

def load_player_assets(skin_type, cloth_type):
    
    if cloth_type > 3:
        cloth_type = 1
    if cloth_type < 1:
        cloth_type = 1
    if skin_type > 2:
        skin_type = 1
    if skin_type < 1:
        skin_type = 1
    
    
    if skin_type == 1:
        playertile1 = pygame.image.load("Skin1.png").convert_alpha()
    if skin_type == 2:
        playertile1 = pygame.image.load("Skin2.png").convert_alpha()
    if cloth_type == 1:
        playertile2 = pygame.image.load("Tshirt1.png").convert_alpha()
    if cloth_type == 2:
        playertile2 = pygame.image.load("Tshirt2.png").convert_alpha()
    if cloth_type == 3:
        playertile2 = pygame.image.load("Tshirt3.png").convert_alpha()

    playertile1 = pygame.transform.scale(playertile1, (200, 200))
    playertile2 = pygame.transform.scale(playertile2, (200, 200))
    return playertile1, playertile2

playertile1, playertile2 = load_player_assets(skin_type, cloth_type)

def draw_player(x, y):
    screen.blit(playertile1, (x, y))
    screen.blit(playertile2, (x, y))


class Player:
    def __init__(self, x, y):
        self.x = x
        self.y = y
        self.speed = 5
        self.image = playertile1
        self.image2 = playertile2
        self.rect = self.image.get_rect(topleft=(self.x, self.y))

    def update_rect(self):
        self.rect = self.image.get_rect(topleft=(self.x, self.y))

mein_inventar = RpgInventory.Inventory()

    



start_game = False



running = True
player = None
clock = pygame.time.Clock()

while running:
    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            sl.live_game_data["player_tile1"] = cloth_type
            sl.live_game_data["player_tile2"] = skin_type
            sl.save_game()  
            running = False
        if event.type == pygame.MOUSEBUTTONDOWN:
            if Sbutton.collidepoint(event.pos):
                start = True
                

            if arrowright_rect.collidepoint(event.pos) and not start_game:
                print("Arrow right clicked")
                cloth_type += 1
                # cycle cloth_type between 1 and 3
                cloth_type = ((cloth_type - 1) % 3) + 1
            if arrowleft_rect.collidepoint(event.pos) and not start_game:
                print("Arrow left clicked")
                cloth_type -= 1
                # cycle cloth_type between 1 and 3
                cloth_type = ((cloth_type - 1) % 3) + 1

            if arrowright_rect2.collidepoint(event.pos) and not start_game:
                print("Arrow right2 clicked")
                skin_type += 1
                # cycle skin_type between 1 and 2
                skin_type = ((skin_type - 1) % 2) + 1
            if arrowleft_rect2.collidepoint(event.pos) and not start_game:
                print("Arrow left2 clicked")
                skin_type -= 1
                # cycle skin_type between 1 and 2
                skin_type = ((skin_type - 1) % 2) + 1
            if checkmark_rect.collidepoint(event.pos) and not start_game:
                print("Checkmark clicked")
                start_game = True
                if player is None:
                    player = Player(int(WIDTH/2 - 80), int(HEIGHT/2 - 80))
                playertile1 = pygame.transform.scale(playertile1, (160, 160))
                playertile2 = pygame.transform.scale(playertile2, (160, 160))
                player.image = playertile1
                player.image2 = playertile2
                player.x = sl.live_game_data["player_x"]
                player.y = sl.live_game_data["player_y"]
                player.update_rect()

        

    screen.fill((0,0,0))

    if not start:
        if Sbutton.collidepoint(pygame.mouse.get_pos()):
            pygame.draw.rect(screen, (0, 200, 200), Sbutton)
        else:
            pygame.draw.rect(screen, (0, 150, 150), Sbutton)
        start_text = font.render("Start Game", True, (255,255,255))
        screen.blit(start_text, (int(WIDTH/2 - 60), int(HEIGHT/2 - 15)))
    if start and not start_game:
        screen.blit(BG, (0, 0))
        screen.blit(arrowright, arrowright_rect)
        screen.blit(arrowleft, arrowleft_rect)
        screen.blit(arrowright, arrowright_rect2)
        screen.blit(arrowleft, arrowleft_rect2)
        screen.blit(checkmark, checkmark_rect)
        if player is None:
            player = Player(500, 500)
        playertile1, playertile2 = load_player_assets(skin_type, cloth_type)
        draw_player(player.x, player.y)

    if start_game:
        keys = pygame.key.get_pressed()
        max_camera_x = bg_manager.map_width_tiles * bg_manager.tile_size - WIDTH
        max_camera_y = bg_manager.map_height_tiles * bg_manager.tile_size - HEIGHT

        center_x = int(WIDTH / 2 - player.rect.width / 2)
        center_y = int(HEIGHT / 2 -player.rect.height / 2)


        if keys[pygame.K_d] or keys[pygame.K_RIGHT]:
            if player.x >= center_x and camera_x < max_camera_x:
                camera_x += camera_speed
            elif player.x < WIDTH - player.rect.width:
                player.x += player.speed

        if keys[pygame.K_a] or keys[pygame.K_LEFT]:
            if player.x <= center_x and camera_x > 0:
                camera_x -= camera_speed
            elif player.x > 0:
                player.x -= player.speed

        if keys[pygame.K_s] or keys[pygame.K_DOWN]:
            if player.y >= center_y and camera_y < max_camera_y:
                camera_y += camera_speed
            elif player.y < HEIGHT - player.rect.height:
                player.y += player.speed

        if keys[pygame.K_w] or keys[pygame.K_UP]:
            if player.y <= center_y and camera_y > 0:
                camera_y -= camera_speed
            elif player.y > 0:
                player.y -= player.speed

        camera_x = max(0, min(camera_x, max_camera_x))
        camera_y = max(0, min(camera_y, max_camera_y))

        sl.live_game_data["camera_x"] = camera_x
        sl.live_game_data["camera_y"] = camera_y
        sl.live_game_data["player_x"] = player.x
        sl.live_game_data["player_y"] = player.y

        if player is not None:
            player.update_rect()

        bg_manager.draw(screen, camera_x, camera_y)
        
        draw_player(player.x, player.y)
        mein_inventar.Inventory(screen, keys)

    



    pygame.display.update()
    clock.tick(60)

pygame.quit()
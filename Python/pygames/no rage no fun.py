import pygame 
import sys
import random

pygame.init()

WIDTH, HEIGHT = 800, 600
screen = pygame.display.set_mode((WIDTH, HEIGHT))
pygame.display.set_caption("No Rage no Fun")

start_btn = pygame.Rect(WIDTH // 2 - 50, HEIGHT // 2 - 25, 100, 50)
btn = pygame.Rect(100,100, 100, 50)
btn2 = pygame.Rect(795,595, 5, 5)
player = pygame.Rect(400, 300, 50, 50)
speed = 5
random_x = random.randint(0, WIDTH - 5)
random_y = random.randint(0, HEIGHT - 5)

buttons = []
level3_initialized = False

WHITE = (255, 255, 255)
BLACK = (0, 0, 0)
GREY = (128, 128, 128)
BLUE = (0, 0, 255)
RED = (255, 0, 0)
font = pygame.font.SysFont(None, 36)

level = 1
start = False
running = True
clock = pygame.time.Clock()

while running:
    clock.tick(60)

    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            running = False

        # 👉 Klick-Events (wichtig!)
        if event.type == pygame.MOUSEBUTTONDOWN:

            if not start:
                if start_btn.collidepoint(event.pos):
                    start = True

            else:
                if level == 1:
                    if btn.collidepoint(event.pos):
                        running = False
                    if btn2.collidepoint(event.pos):
                        level = 2

                elif level == 3:
                    # 👉 btn2 zuerst prüfen
                    if btn2.collidepoint(event.pos):
                        level = 4
                        level3_initialized = False
                    else:
                        for button in buttons:
                            if button.collidepoint(event.pos):
                                running = False

    screen.fill(BLACK)

    # Startscreen
    if not start:
        pygame.draw.rect(screen, WHITE, start_btn)

    else:
        # ---------------- LEVEL 1 ----------------
        if level == 1:
            pygame.draw.rect(screen, WHITE, btn)
            text_surface = font.render("Drücke den knopf", True, WHITE)
            screen.blit(text_surface, (400, 300))
            pygame.draw.rect(screen, GREY, btn2)

        # ---------------- LEVEL 2 ----------------
        elif level == 2:
            pygame.draw.rect(screen, BLUE, player)

            text_surface = font.render("gehe ins ziel", True, WHITE)
            screen.blit(text_surface, (400, 300))

            btn2.y = 0
            btn.x = random_x
            btn.y = random_y
            pygame.draw.rect(screen, WHITE, btn)

            key = pygame.key.get_pressed()
            if key[pygame.K_w]:
                player.y -= speed
            if key[pygame.K_s]:
                player.y += speed
            if key[pygame.K_a]:
                player.x -= speed
            if key[pygame.K_d]:
                player.x += speed

            if player.colliderect(btn):
                random_x = random.randint(0, WIDTH - 100)
                random_y = random.randint(0, HEIGHT - 50)

            if player.colliderect(btn2):
                level = 3

        # ---------------- LEVEL 3 ----------------
        elif level == 3:

            # 👉 Buttons nur EINMAL erstellen
            if not level3_initialized:
                buttons.clear()

                for i in range(3):
                    for j in range(3):
                        btn3 = pygame.Rect(100 + i * 250, 100 + j * 200, 100, 50)
                        buttons.append(btn3)

                btn2 = pygame.Rect(350, 500, 100, 50)

                level3_initialized = True

            # Zeichnen
            for button in buttons:
                pygame.draw.rect(screen, WHITE, button)

            

        # ---------------- LEVEL 4 ----------------
        if level == 4:
            pass

    pygame.display.flip()

pygame.quit()
sys.exit()
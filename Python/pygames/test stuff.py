import pygame
import sys

pygame.init()
WIDTH, HEIGHT = 800, 600 
screen = pygame.display.set_mode((WIDTH, HEIGHT))
pygame.display.set_caption("Grid Movement")

cube = pygame.Rect(100, 100, 50, 50)
snap_to_grid = 50
btn = pygame.Rect(350, 250, 100, 50)

clock = pygame.time.Clock() 
start = False

running = True
while running:
    # 1. Event-Verarbeitung (WICHTIG: Alles hier rein!)
    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            running = False
        
        # Nur wenn das Spiel gestartet ist, Tasten prüfen
        if start and event.type == pygame.KEYDOWN:
            if event.key == pygame.K_d:
                cube.x += snap_to_grid
            if event.key == pygame.K_a:
                cube.x -= snap_to_grid
            if event.key == pygame.K_w:
                cube.y -= snap_to_grid
            if event.key == pygame.K_s:
                cube.y += snap_to_grid

        # Button Klick prüfen
        if not start and event.type == pygame.MOUSEBUTTONDOWN:
            if btn.collidepoint(event.pos):
                start = True
        if start and event.type == pygame.MOUSEBUTTONDOWN:
            cube.topleft = event.pos

    # 2. Logik (Spielfeldbegrenzung optional hier)
    if start:
        cube.x = max(0, min(cube.x, WIDTH - cube.width))
        cube.y = max(0, min(cube.y, HEIGHT - cube.height))

    # snap to grid
    if start:
        cube.x = (cube.x // snap_to_grid) * snap_to_grid
        cube.y = (cube.y // snap_to_grid) * snap_to_grid

    # 3. Zeichnen
    screen.fill((0, 0, 0))

    if start:
        pygame.draw.rect(screen, (255, 0, 0), cube)
    else:
        # Hover-Effekt für den Button (optional)
        color = (200, 200, 200) if btn.collidepoint(pygame.mouse.get_pos()) else (255, 255, 255)
        pygame.draw.rect(screen, color, btn)

    pygame.display.flip()
    clock.tick(60)

pygame.quit()
sys.exit()


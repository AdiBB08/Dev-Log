import pygame
import sys

def run_start_screen(screen):
    font = pygame.font.SysFont("Arial", 50, bold=True)
    small_font = pygame.font.SysFont("Arial", 30)
    slots = [
        {"name": "Welt 1", "file": "world1", "rect": pygame.Rect(400, 200, 400, 80)},
        {"name": "Welt 2", "file": "world2", "rect": pygame.Rect(400, 350, 400, 80)},
        {"name": "Welt 3", "file": "world3", "rect": pygame.Rect(400, 500, 400, 80)}
    ]
    pygame.mouse.set_visible(True)
    while True:
        screen.fill((20, 20, 40))
        mouse_pos = pygame.mouse.get_pos()
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                pygame.quit(); sys.exit()
            if event.type == pygame.MOUSEBUTTONDOWN:
                for slot in slots:
                    if slot["rect"].collidepoint(mouse_pos):
                        pygame.mouse.set_visible(False)
                        return slot["file"]
        for slot in slots:
            color = (80, 80, 150) if slot["rect"].collidepoint(mouse_pos) else (50, 50, 80)
            pygame.draw.rect(screen, color, slot["rect"], border_radius=10)
            txt = small_font.render(slot["name"], True, (255, 255, 255))
            screen.blit(txt, (slot["rect"].centerx - 40, slot["rect"].centery - 15))
        pygame.display.flip()

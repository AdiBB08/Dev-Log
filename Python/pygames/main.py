import pygame
import sys
import genbgandplayer
import slimespawn
import start_screen

pygame.init()
screen = pygame.display.set_mode((1200, 800))
pygame.display.set_caption("Adventure Game")
clock = pygame.time.Clock()

chosen_world = start_screen.run_start_screen(screen)
genbgandplayer.set_world_file(chosen_world)
genbgandplayer.init()
slimespawn.init_slimes()

last_spawn_time = pygame.time.get_ticks()
spawn_delay = 5000 
running = True

while running:
    clock.tick(60)
    current_time = pygame.time.get_ticks()

    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            genbgandplayer.save_game()
            slimespawn.save_slimes()
            running = False
        
        if genbgandplayer.hp <= 0 and event.type == pygame.MOUSEBUTTONDOWN:
            if pygame.Rect(450, 500, 300, 80).collidepoint(event.pos):
                genbgandplayer.hp = 100
                genbgandplayer.player.topleft = (5000, 5000)
                slimespawn.slimes.clear()
                pygame.mouse.set_visible(False)

    if genbgandplayer.hp > 0:
        if current_time - last_spawn_time > spawn_delay and len(slimespawn.slimes) < 15:
            slimespawn.spawn_slime_near_player()
            last_spawn_time = current_time

        slimespawn.move_slimes()
        genbgandplayer.check_damage(slimespawn.slimes)
        genbgandplayer.update_and_draw(screen, slimespawn.slimes, slimespawn.slime_img)
    else:
        screen.fill((30, 0, 0))
        font = pygame.font.SysFont("Arial", 80, bold=True)
        screen.blit(font.render("GAME OVER", True, (255, 0, 0)), (380, 300))
        pygame.mouse.set_visible(True)
        # Respawn Button zeichnen
        btn = pygame.Rect(450, 500, 300, 80)
        pygame.draw.rect(screen, (60, 60, 60), btn, border_radius=10)
        screen.blit(pygame.font.SysFont("Arial", 40).render("RESPAWN", True, (255, 255, 255)), (510, 515))

    pygame.display.flip()

pygame.quit()

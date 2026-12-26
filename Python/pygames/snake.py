import pygame
import random

pygame.init()
pygame.display.set_caption("Reaction Time Test")
screen = pygame.display.set_mode((400, 300))
clock = pygame.time.Clock()

snaketile = pygame.Rect(200, 150, 20, 20)
apple = pygame.Rect(100, 100, 20, 20)
waitlag = 0
score = 0
direction = 0

length = 0
clones = []
running = True

while running:
    clock.tick(10)
    screen.fill((255, 255, 255))
    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            running = False

        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_w:
                direction = 1
            if event.key == pygame.K_s:
                direction = 2
            if event.key == pygame.K_a:
                direction = 3
            if event.key == pygame.K_d:
                direction = 4
            
        
    pygame.draw.rect(screen, (0, 0, 0), snaketile)
    pygame.draw.rect(screen, (255, 0, 0), apple)

    if snaketile.colliderect(apple):
        score += 1
        length += 1
        # place apple at a random grid position
        apple.x = random.randrange(0, 400, 20)
        apple.y = random.randrange(0, 300, 20)

    if direction == 1:
        snaketile.y -= 20
    if direction == 2:
        snaketile.y += 20
    if direction == 3:
        snaketile.x -= 20
    if direction == 4:
        snaketile.x += 20

    # update clones to follow the head
    if length > 0:
        clones.insert(0, pygame.Rect(snaketile.x, snaketile.y, 20, 20))
        # keep only the needed number of segments
        while len(clones) > length:
            clones.pop()

    for clone in clones:
        pygame.draw.rect(screen, (0, 255, 0), clone)

    # wrap around screen
    if snaketile.x < 0:
        snaketile.x = 380
    if snaketile.x > 380:
        snaketile.x = 0
    if snaketile.y < 0:
        snaketile.y = 280
    if snaketile.y > 280:
        snaketile.y = 0


    pygame.display.flip()
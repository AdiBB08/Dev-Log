import pygame
import random

pygame.init()

# Fenster
screen = pygame.display.set_mode((800, 600))
pygame.display.set_caption("Ping Pong")

# Paddle
paddle1 = pygame.Rect(50, 250, 10, 100)
paddle2 = pygame.Rect(740, 250, 10, 100)
paddle1_y = float(paddle1.y)
paddle2_y = float(paddle2.y)
paddle_speed = 5
max_balls = 2  # Maximale Anzahl an Bällen gleichzeitig

# Bälle als Liste von Dicts
balls = []
# Startball
if len(balls) < max_balls:
    balls.append({
        "rect": pygame.Rect(400, 300, 20, 20),
        "speed_x": random.choice([-1, 1]),
        "speed_y": random.choice([-1, 1])
    })

speed_increase = 0.2  # Ball wird schneller bei Paddle-Treffer
running = True
clock = pygame.time.Clock()

while running:
    key = pygame.key.get_pressed()
    screen.fill((0, 0, 0))

    # Paddle-Bewegung
    if key[pygame.K_w] and paddle1_y > 0:
        paddle1_y -= paddle_speed
    if key[pygame.K_s] and paddle1_y < 500:
        paddle1_y += paddle_speed
    if key[pygame.K_UP] and paddle2_y > 0:
        paddle2_y -= paddle_speed
    if key[pygame.K_DOWN] and paddle2_y < 500:
        paddle2_y += paddle_speed

    paddle1.y = int(paddle1_y)
    paddle2.y = int(paddle2_y)

    pygame.draw.rect(screen, (255, 255, 255), paddle1)
    pygame.draw.rect(screen, (255, 255, 255), paddle2)

    # Alle Bälle bewegen und zeichnen
    new_balls = []  # Hier sammeln wir neue Bälle für diesen Frame
    for ball in balls:
        rect = ball["rect"]
        rect.x += ball["speed_x"]
        rect.y += ball["speed_y"]
        

        # Kollision mit oben/unten
        if rect.top <= 0 or rect.bottom >= 600:
            ball["speed_y"] *= -1

        # Kollision mit Paddle
        if rect.colliderect(paddle1) or rect.colliderect(paddle2):
            ball["speed_x"] *= -1
            if ball["speed_x"] > 0:
                ball["speed_x"] += speed_increase
            else:
                ball["speed_x"] -= speed_increase

            # Neuen Ball erzeugen
            if len(balls) + len(new_balls) < max_balls:
                new_ball = {
                    "rect": pygame.Rect(random.randint(400, 600),random.randint(200,300), 20, 20),
                    "speed_x": random.choice([-1, 1]),
                    "speed_y": random.choice([-1, 1])
                }
                new_balls.append(new_ball)

        # Punkt erzielt → Ball zurücksetzen
        if rect.left <= 0 or rect.right >= 800:
            rect.center = (400, 300)
            ball["speed_x"] = random.choice([-1, 1])
            ball["speed_y"] = random.choice([-1, 1])

        pygame.draw.rect(screen, (255, 255, 255), rect)

    # Neue Bälle der Liste hinzufügen
    balls.extend(new_balls)

    # Events
    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            running = False

    pygame.display.flip()
    clock.tick(120)
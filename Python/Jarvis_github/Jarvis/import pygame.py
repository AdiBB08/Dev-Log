import pygame
import random
import sys

WIDTH, HEIGHT = 300, 600
BLOCK_SIZE = 30
COLS, ROWS = WIDTH // BLOCK_SIZE, HEIGHT // BLOCK_SIZE
FPS = 60

BLACK   = (0, 0, 0)
GRAY    = (128, 128, 128)
WHITE   = (255, 255, 255)
COLORS  = [
    (0, 255, 255),
    (0, 0, 255),
    (255, 165, 0),
    (255, 255, 0),
    (0, 255, 0),
    (128, 0, 128),
    (255, 0, 0)
]

SHAPES = [
    [[1, 1, 1, 1]],
    [[1, 1, 1],
     [0, 1, 0]],
    [[1, 1, 0],
     [0, 1, 1]],
    [[0, 1, 1],
     [1, 1, 0]],
    [[1, 1],
     [1, 1]],
    [[1, 0, 0],
     [1, 1, 1]],
    [[0, 0, 1],
     [1, 1, 1]]
]

def rotate(shape):
    return [list(row) for row in zip(*shape[::-1])]

def check_collision(board, shape, offset):
    off_x, off_y = offset
    for y, row in enumerate(shape):
        for x, cell in enumerate(row):
            if cell:
                if (x + off_x < 0 or x + off_x >= COLS or
                    y + off_y >= ROWS or
                    board[y + off_y][x + off_x]):
                    return True
    return False

def remove_full_rows(board):
    new_board = [row for row in board if any(cell == 0 for cell in row)]
    removed = ROWS - len(new_board)
    new_board = [[0]*COLS for _ in range(removed)] + new_board
    return new_board, removed

class Tetris:
    def __init__(self):
        pygame.init()
        self.screen = pygame.display.set_mode((WIDTH, HEIGHT))
        pygame.display.set_caption("Tetris")
        self.clock = pygame.time.Clock()
        self.board = [[0]*COLS for _ in range(ROWS)]
        self.new_piece()
        self.drop_time = 0
        self.drop_speed = 500

    def new_piece(self):
        self.shape = random.choice(SHAPES)
        self.color = random.choice(COLORS)
        self.x = COLS // 2 - len(self.shape[0]) // 2
        self.y = 0
        if check_collision(self.board, self.shape, (self.x, self.y)):
            self.game_over()

    def game_over(self):
        pygame.quit()
        sys.exit()

    def lock_piece(self):
        for y, row in enumerate(self.shape):
            for x, cell in enumerate(row):
                if cell:
                    self.board[self.y + y][self.x + x] = self.color
        self.board, _ = remove_full_rows(self.board)
        self.new_piece()

    def move(self, dx, dy):
        new_x, new_y = self.x + dx, self.y + dy
        if not check_collision(self.board, self.shape, (new_x, new_y)):
            self.x, self.y = new_x, new_y
            return True
        return False

    def rotate_piece(self):
        new_shape = rotate(self.shape)
        if not check_collision(self.board, new_shape, (self.x, self.y)):
            self.shape = new_shape

    def draw_board(self):
        self.screen.fill(BLACK)
        for y, row in enumerate(self.board):
            for x, cell in enumerate(row):
                if cell:
                    pygame.draw.rect(self.screen, cell,
                                     (x*BLOCK_SIZE, y*BLOCK_SIZE, BLOCK_SIZE, BLOCK_SIZE))
                    pygame.draw.rect(self.screen, GRAY,
                                     (x*BLOCK_SIZE, y*BLOCK_SIZE, BLOCK_SIZE, BLOCK_SIZE), 1)
        for y, row in enumerate(self.shape):
            for x, cell in enumerate(row):
                if cell:
                    px = (self.x + x) * BLOCK_SIZE
                    py = (self.y + y) * BLOCK_SIZE
                    pygame.draw.rect(self.screen, self.color,
                                     (px, py, BLOCK_SIZE, BLOCK_SIZE))
                    pygame.draw.rect(self.screen, GRAY,
                                     (px, py, BLOCK_SIZE, BLOCK_SIZE), 1)
        pygame.display.flip()

    def run(self):
        while True:
            dt = self.clock.tick(FPS)
            self.drop_time += dt
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    pygame.quit()
                    return
                if event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_LEFT:
                        self.move(-1, 0)
                    elif event.key == pygame.K_RIGHT:
                        self.move(1, 0)
                    elif event.key == pygame.K_DOWN:
                        self.move(0, 1)
                    elif event.key == pygame.K_UP:
                        self.rotate_piece()
                    elif event.key == pygame.K_SPACE:
                        while self.move(0, 1):
                            pass
                        self.lock_piece()
            if self.drop_time > self.drop_speed:
                if not self.move(0, 1):
                    self.lock_piece()
                self.drop_time = 0
            self.draw_board()

if __name__ == "__main__":
    Tetris().run()

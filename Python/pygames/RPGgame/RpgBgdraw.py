import pygame
import random

class Bgdraw:
    def __init__(self, screen, map_withd_tiles=200, map_height_tiles=200, tile_sitze=32):
        self.tile_size = tile_sitze
        self.map_width_tiles = map_withd_tiles
        self.map_height_tiles = map_height_tiles
        self.screen = screen

        raw_tiles = [ 
            pygame.image.load("GrassTile1.png").convert(),
            pygame.image.load("GrassTile2.png").convert(),
            pygame.image.load("GrassTile3.png").convert(),
            pygame.image.load("GrassTile4.png").convert()
        ]

        self.tiles = [pygame.transform.scale(img, (self.tile_size, self.tile_size)) for img in raw_tiles]

        self.grid = []

        for _ in range(self.map_height_tiles):
            row = [random.choice(self.tiles) for _ in range(self.map_width_tiles)]
            self.grid.append(row)

    
    def draw(self, screen, screen_x, screen_y):
        screen_width, screen_height = screen.get_size()

        for row_idx, row in enumerate(self.grid):
            for col_idx, tile in enumerate(row):
                x = col_idx * self.tile_size - screen_x
                y = row_idx * self.tile_size - screen_y

                
                if -self.tile_size < x < screen_width and -self.tile_size < y < screen_height:
                    screen.blit(tile, (x, y))

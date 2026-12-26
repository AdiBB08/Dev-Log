import pygame 

class Inventory:
    def __init__(self):
        self.inv = False
        self.image = pygame.image.load("inventory.png").convert_alpha()
        # Merkt sich, ob TAB im letzten Frame gedrückt war
        self.tab_was_pressed = False 

    def Inventory(self, screen, keys):
        # 1. Prüfen, ob TAB GERADE JETZT gedrückt wird, aber im letzten Frame NICHT gedrückt war
        if keys[pygame.K_TAB] and not self.tab_was_pressed:
            self.inv = not self.inv # Schaltet True auf False und umgekehrt
            
        # 2. Wenn ESC gedrückt wird, schließen wir das Inventar direkt
        if keys[pygame.K_ESCAPE] and self.inv:
            self.inv = False

        # 3. WICHTIG: Aktualisiere den Zustand für den nächsten Frame
        self.tab_was_pressed = keys[pygame.K_TAB]

        # 4. Zeichnen
        if self.inv:
            screen.blit(self.image, (0, 0))

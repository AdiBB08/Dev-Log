
#include "raylib.h"
int main() {

    InitWindow(800,600, "First Game");
    SetTargetFPS(60);

    int x = 375;
    int y = 275;

    int velX = 0;
    int velY = 0;

    bool istGruen = true;

    while (!WindowShouldClose()) {
        bool movingDiagonally =
            (IsKeyDown(KEY_D) || IsKeyDown(KEY_A)) &&
            (IsKeyDown(KEY_W) || IsKeyDown(KEY_S)); 
        int movementSpeed = movingDiagonally ? 7 : 10;

        if (IsKeyDown(KEY_D)) {
            velX = movementSpeed;
        }

        if (IsKeyDown(KEY_A)) {
            velX = -movementSpeed;
        }
        if (IsKeyDown(KEY_W)) {
            velY = -movementSpeed;
        }
        if (IsKeyDown(KEY_S)) {
            velY = movementSpeed;
        }

        if (IsKeyDown(KEY_SPACE)) {
            istGruen = !istGruen;
        }
        x += velX;
        y += velY;

        velX *= 0.99;
        velY *= 0.99;

        if (x < 0) {
            x = 0;
        }
        if (x > 750) {
            x = 750;
        }
        if (y < 0) {
            y = 0;
        }
        if (y > 550) {
            y = 550;
        }

        BeginDrawing();
            ClearBackground(RAYWHITE);
            Color aktuelleFarbe = istGruen ? GREEN : RED;
            DrawRectangle(x, y, 50, 50, aktuelleFarbe);
        EndDrawing();
        
    }

    CloseWindow();
    return 0;

}


"Start-Process -FilePath 'C:\Users\adiw5\Desktop\CODING\Cpp\game.exe'"
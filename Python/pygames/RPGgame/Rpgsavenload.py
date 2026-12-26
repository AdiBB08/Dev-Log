import json
import os
import time

DATA_DIR = os.path.dirname(os.path.abspath(__file__))
FILENAME = os.path.join(DATA_DIR, "data.json")

live_game_data = {
    "Money": 0,
    "plevel": 1,
    "inventory": [0, 0, 0, 0, 0,
                  0, 0, 0, 0, 0,
                  0, 0, 0, 0, 0,],
    "camera_x": 0,
    "camera_y": 0,
    "player_x": 0,
    "player_y": 0,
    
    "player_tile1": 1,
    "player_tile2": 1
}

def save_game():
    os.makedirs(os.path.dirname(FILENAME), exist_ok=True)
    with open(FILENAME, "w") as file:
        json.dump(live_game_data, file, indent=4)
    print(f"Game saved successfully to {FILENAME}!")

def update_game_data(key, new_value):
    live_game_data[key] = new_value
    save_game()

def load_game_data():
    global live_game_data
    if os.path.exists(FILENAME):
        with open(FILENAME, "r") as file:
            data = json.load(file)
            live_game_data.update(data)
    else:
        print("No saved game data found. Starting a new game.")
        



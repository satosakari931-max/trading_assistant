# ...existing code...
import sys
from ui.gui import GUI

def main():
    gui = GUI()
    # create_window() starts the Qt event loop and returns its exit code
    sys.exit(gui.create_window())

if __name__ == "__main__":
    main()
# ...existing code...
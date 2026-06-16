from app import create_app

app = create_app()

if __name__ == '__main__':
    # debug=True gives you:
    # 1. Auto-reload when you save a file
    # 2. Detailed error pages in the browser
    # NEVER run debug=True in production
    app.run(debug=True)
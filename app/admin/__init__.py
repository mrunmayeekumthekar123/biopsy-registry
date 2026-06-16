@app.route('/')
def root():
    return redirect(url_for('auth.login'))
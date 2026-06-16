from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_bcrypt import Bcrypt
from app.config import Config
from flask import redirect, url_for

# These are extensions — initialized here but not yet
# attached to a Flask app. We attach them inside create_app().
# This pattern (called the application factory pattern) means
# you can create multiple app instances — one for development,
# one for testing — with different configs. Critical for testing.
db = SQLAlchemy()
bcrypt = Bcrypt()

def create_app(config_class=Config):
    app = Flask(__name__, template_folder='templates')
    app.config.from_object(config_class)

    # Attach extensions to this app instance
    db.init_app(app)
    bcrypt.init_app(app)

    # Register blueprints — each blueprint is a module of routes
    from app.auth.routes import auth_bp
    from app.cases.routes import cases_bp
    from app.admin.routes import admin_bp

    app.register_blueprint(auth_bp, url_prefix='/auth')
    app.register_blueprint(cases_bp, url_prefix='/cases')
    app.register_blueprint(admin_bp, url_prefix='/admin')

    # RLS middleware — runs before every single request.
    # This is where we set the PostgreSQL session variable
    # that makes Row Level Security work.
    from app.middleware import set_rls_context
    app.before_request(set_rls_context)

    @app.route('/')
    def root():
        return redirect(url_for('auth.login'))

    return app
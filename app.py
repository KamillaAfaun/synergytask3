from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

from flask import Flask, abort, flash, redirect, render_template, request, url_for
from flask_login import LoginManager, UserMixin, current_user, login_required, login_user, logout_user
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Table, Text, select
from sqlalchemy.orm import Mapped, mapped_column, relationship
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = Path(__file__).resolve().parent
app = Flask(__name__)
app.config["SECRET_KEY"] = "replace-this-key-before-production"
app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{BASE_DIR / 'instance' / 'blog.db'}"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message = "Сначала войдите в систему."

subscriptions = Table(
    "subscriptions", db.metadata,
    Column("subscriber_id", ForeignKey("user.id"), primary_key=True),
    Column("author_id", ForeignKey("user.id"), primary_key=True),
)

post_tags = Table(
    "post_tags", db.metadata,
    Column("post_id", ForeignKey("post.id"), primary_key=True),
    Column("tag_id", ForeignKey("tag.id"), primary_key=True),
)

class User(UserMixin, db.Model):
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    posts: Mapped[list["Post"]] = relationship(back_populates="author", cascade="all, delete-orphan")
    comments: Mapped[list["Comment"]] = relationship(back_populates="author", cascade="all, delete-orphan")
    following: Mapped[list["User"]] = relationship(
        secondary=subscriptions,
        primaryjoin=id == subscriptions.c.subscriber_id,
        secondaryjoin=id == subscriptions.c.author_id,
        backref="followers",
    )

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    def is_following(self, user: "User") -> bool:
        return user in self.following

class Post(db.Model):
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(180))
    body: Mapped[str] = mapped_column(Text)
    is_public: Mapped[bool] = mapped_column(Boolean, default=True)
    access_code: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    author_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    author: Mapped[User] = relationship(back_populates="posts")
    tags: Mapped[list["Tag"]] = relationship(secondary=post_tags, back_populates="posts")
    comments: Mapped[list["Comment"]] = relationship(back_populates="post", cascade="all, delete-orphan")

class Tag(db.Model):
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    posts: Mapped[list[Post]] = relationship(secondary=post_tags, back_populates="tags")

class Comment(db.Model):
    id: Mapped[int] = mapped_column(primary_key=True)
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    author_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    post_id: Mapped[int] = mapped_column(ForeignKey("post.id"))
    author: Mapped[User] = relationship(back_populates="comments")
    post: Mapped[Post] = relationship(back_populates="comments")

@login_manager.user_loader
def load_user(user_id: str) -> Optional[User]:
    return db.session.get(User, int(user_id))

def parse_tags(raw: str) -> list[Tag]:
    names = sorted({p.strip().lower() for p in raw.split(",") if p.strip()})
    result = []
    for name in names:
        tag = db.session.scalar(select(Tag).where(Tag.name == name))
        if tag is None:
            tag = Tag(name=name)
            db.session.add(tag)
        result.append(tag)
    return result

@app.route("/")
def index():
    tag = request.args.get("tag", "").strip().lower()
    sort = request.args.get("sort", "new")
    stmt = select(Post).where(Post.is_public.is_(True))
    if tag:
        stmt = stmt.join(Post.tags).where(Tag.name == tag)
    stmt = stmt.order_by(Post.title.asc() if sort == "title" else Post.created_at.asc() if sort == "old" else Post.created_at.desc())
    posts = db.session.scalars(stmt).unique().all()
    tags = db.session.scalars(select(Tag).order_by(Tag.name)).all()
    return render_template("index.html", posts=posts, tags=tags, selected_tag=tag, sort=sort)

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if len(username) < 3 or len(password) < 6:
            flash("Имя — от 3 символов, пароль — от 6.", "error")
        elif db.session.scalar(select(User).where(User.username == username)):
            flash("Такой пользователь уже существует.", "error")
        else:
            user = User(username=username)
            user.set_password(password)
            db.session.add(user); db.session.commit(); login_user(user)
            return redirect(url_for("index"))
    return render_template("auth.html", mode="register")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        user = db.session.scalar(select(User).where(User.username == request.form.get("username", "").strip()))
        if user and user.check_password(request.form.get("password", "")):
            login_user(user); return redirect(url_for("index"))
        flash("Неверные данные для входа.", "error")
    return render_template("auth.html", mode="login")

@app.route("/logout")
@login_required
def logout():
    logout_user(); return redirect(url_for("index"))

@app.route("/post/new", methods=["GET", "POST"])
@login_required
def create_post():
    if request.method == "POST":
        title = request.form.get("title", "").strip(); body = request.form.get("body", "").strip()
        hidden = request.form.get("visibility") == "hidden"
        code = request.form.get("access_code", "").strip() or None
        if not title or not body or (hidden and not code):
            flash("Заполните заголовок, текст и код для скрытого поста.", "error")
        else:
            post = Post(title=title, body=body, is_public=not hidden, access_code=code if hidden else None,
                        author=current_user, tags=parse_tags(request.form.get("tags", "")))
            db.session.add(post); db.session.commit()
            return redirect(url_for("view_post", post_id=post.id))
    return render_template("post_form.html", post=None)

@app.route("/post/<int:post_id>", methods=["GET", "POST"])
def view_post(post_id: int):
    post = db.get_or_404(Post, post_id)
    owner = current_user.is_authenticated and current_user.id == post.author_id
    if not post.is_public and not owner and request.args.get("code") != post.access_code:
        return render_template("request_access.html", post=post), 403
    if request.method == "POST":
        if not current_user.is_authenticated:
            return redirect(url_for("login"))
        body = request.form.get("body", "").strip()
        if body:
            db.session.add(Comment(body=body, author=current_user, post=post)); db.session.commit()
        return redirect(url_for("view_post", post_id=post.id))
    return render_template("post_detail.html", post=post)

@app.route("/post/<int:post_id>/access", methods=["POST"])
def access_post(post_id: int):
    post = db.get_or_404(Post, post_id)
    code = request.form.get("access_code", "")
    if code == post.access_code:
        return redirect(url_for("view_post", post_id=post.id, code=code))
    flash("Неверный код доступа.", "error")
    return redirect(url_for("view_post", post_id=post.id))

@app.route("/post/<int:post_id>/edit", methods=["GET", "POST"])
@login_required
def edit_post(post_id: int):
    post = db.get_or_404(Post, post_id)
    if post.author_id != current_user.id: abort(403)
    if request.method == "POST":
        hidden = request.form.get("visibility") == "hidden"
        post.title = request.form.get("title", "").strip(); post.body = request.form.get("body", "").strip()
        post.is_public = not hidden; post.access_code = request.form.get("access_code", "").strip() if hidden else None
        post.tags = parse_tags(request.form.get("tags", "")); db.session.commit()
        return redirect(url_for("view_post", post_id=post.id))
    return render_template("post_form.html", post=post)

@app.route("/post/<int:post_id>/delete", methods=["POST"])
@login_required
def delete_post(post_id: int):
    post = db.get_or_404(Post, post_id)
    if post.author_id != current_user.id: abort(403)
    db.session.delete(post); db.session.commit(); return redirect(url_for("profile", username=current_user.username))

@app.route("/users")
def users():
    return render_template("users.html", users=db.session.scalars(select(User).order_by(User.username)).all())

@app.route("/user/<username>")
def profile(username: str):
    user = db.session.scalar(select(User).where(User.username == username))
    if not user: abort(404)
    stmt = select(Post).where(Post.author_id == user.id)
    if not (current_user.is_authenticated and current_user.id == user.id): stmt = stmt.where(Post.is_public.is_(True))
    return render_template("profile.html", profile_user=user, posts=db.session.scalars(stmt.order_by(Post.created_at.desc())).all())

@app.route("/user/<int:user_id>/follow", methods=["POST"])
@login_required
def follow(user_id: int):
    user = db.get_or_404(User, user_id)
    if user.id != current_user.id and not current_user.is_following(user):
        current_user.following.append(user); db.session.commit()
    return redirect(url_for("profile", username=user.username))

@app.route("/user/<int:user_id>/unfollow", methods=["POST"])
@login_required
def unfollow(user_id: int):
    user = db.get_or_404(User, user_id)
    if current_user.is_following(user): current_user.following.remove(user); db.session.commit()
    return redirect(url_for("profile", username=user.username))

@app.route("/feed")
@login_required
def feed():
    ids = [u.id for u in current_user.following]
    posts = [] if not ids else db.session.scalars(select(Post).where(Post.author_id.in_(ids), Post.is_public.is_(True)).order_by(Post.created_at.desc())).all()
    return render_template("feed.html", posts=posts)

with app.app_context():
    db.create_all()

if __name__ == "__main__":
    app.run(debug=True)

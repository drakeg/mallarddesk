"""Gives an older installation's database and database user their present name. Runs before migrate; safe to run every time.

Installations made before December 2026 have both under the app's first name. Nothing in the database changes.
Only the standard names are touched: an installation that sets DB_NAME or DB_USER itself keeps what it chose.
"""
import os
import secrets
import sys

OLD, NEW = "workstead", "mallarddesk"
HELPER = "mallarddesk_rename"

def rename(host, port, name, user, password):
    """Returns what was done, in words, or an empty string."""
    import psycopg
    from psycopg import sql
    def connect(database, role, secret=password):
        return psycopg.connect(host=host, port=port or 5432, dbname=database, user=role, password=secret, autocommit=True, connect_timeout=10)
    if NEW not in (name, user):
        return ""
    try:
        connect(name, user).close()
        return ""
    except psycopg.OperationalError:
        pass
    done = []
    for role in [user] + ([OLD] if user == NEW else []):
        try:
            session = connect("postgres", role)
        except psycopg.OperationalError:
            continue
        with session:
            found = {row[0] for row in session.execute("SELECT datname FROM pg_database WHERE datname IN (%s, %s)", (OLD, NEW))}
            if name == NEW and found == {OLD}:
                session.execute(sql.SQL("ALTER DATABASE {} RENAME TO {}").format(sql.Identifier(OLD), sql.Identifier(NEW)))
                done.append("database")
            if role != user:
                # Nobody can rename the user they are signed in as, so a helper does it and is removed again.
                key = secrets.token_urlsafe(24)
                session.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(HELPER)))
                session.execute(sql.SQL("CREATE ROLE {} SUPERUSER LOGIN PASSWORD {}").format(sql.Identifier(HELPER), sql.Literal(key)))
        if role != user:
            with connect("postgres", HELPER, key) as helper:
                helper.execute(sql.SQL("ALTER ROLE {} RENAME TO {}").format(sql.Identifier(OLD), sql.Identifier(NEW)))
                # A renamed user loses a password stored in the older format.
                helper.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(NEW), sql.Literal(password)))
            done.append("user")
            with connect("postgres", user) as session:
                session.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(HELPER)))
        break
    return " and ".join(done)

if __name__ == "__main__":
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "app.settings")
    from django.conf import settings
    database = settings.DATABASES["default"]
    if database["ENGINE"].endswith("postgresql"):
        try:
            done = rename(database["HOST"], database["PORT"], database["NAME"], database["USER"], database["PASSWORD"])
            if done:
                print(f"The {done} from an older installation now has the name {NEW}.")
        except Exception as problem:
            print(f"The older database could not be renamed: {problem}\nTo keep the old names, set DB_NAME={OLD} and DB_USER={OLD}.", file=sys.stderr)
            sys.exit(1)

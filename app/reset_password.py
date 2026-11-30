"""Set a new dashboard password from inside the container:
    docker exec -it <container> python -m app.reset_password
Everyone is signed out."""
import getpass, sys
from . import auth, db

def main():
    db.init()
    pw = getpass.getpass("New password: ")
    if len(pw) < auth.MIN_LEN:
        sys.exit(f"The password must be at least {auth.MIN_LEN} characters.")
    if pw != getpass.getpass("Repeat it: "):
        sys.exit("The two entries do not match.")
    auth.set_password(pw)
    db.checkpoint()
    print("Password changed. Existing sessions were signed out.")

if __name__ == "__main__":
    main()

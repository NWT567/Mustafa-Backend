import os

import pymysql


def connect():
    return pymysql.connect(
        unix_socket=os.getenv("MUSTAFA_DB_SOCKET", "/tmp/mysql.sock"),
        user=os.getenv("MUSTAFA_DB_USER", "mustafa_auth_app"),
        database=os.getenv("MUSTAFA_DB_NAME", "mustafa_coffee_auth"),
        password=os.environ["MUSTAFA_DB_PASSWORD"],
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=True,
    )

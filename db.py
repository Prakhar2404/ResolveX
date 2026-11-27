# ============================================================
# RESOLVEX - DATABASE CONNECTION
# ============================================================

import mysql.connector
from mysql.connector import Error

from config import (
    DB_HOST,
    DB_USER,
    DB_PASSWORD,
    DB_NAME
)


# ============================================================
# DATABASE CONNECTION FUNCTION
# ============================================================

def get_connection():

    try:

        connection = mysql.connector.connect(

            host=DB_HOST,

            user=DB_USER,

            password=DB_PASSWORD,

            database=DB_NAME

        )

        if connection.is_connected():

            return connection

        return None


    except Error as error:

        print(
            "Database connection error:",
            error
        )

        return None


# ============================================================
# TEST DATABASE CONNECTION
# ============================================================

if __name__ == "__main__":

    connection = get_connection()


    if connection:

        print(
            "ResolveX database connected successfully!"
        )

        connection.close()

    else:

        print(
            "Unable to connect to ResolveX database."
        )
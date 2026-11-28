# AI SLOP EXAMPLE: do not use or deploy. Kept only to compare with pasada/pipeline/.
# Every problem here is listed in NOTES.md with the fix used in the real code.
import os, sqlite3, csv

results = []          # global state shared between runs
conn = sqlite3.connect("pasada.db")


def process_data(folder="data/raw", rows=[]):   # mutable default argument
    for root, dirs, files in os.walk(folder):
        for f in files:
            try:
                for r in csv.reader(open(os.path.join(root, f))):   # file never closed, header treated as data
                    if r[0] == "date":
                        continue
                    fare = int(r[5]) * 13 + int(r[6]) * 10.4      # fare rule copied inline, no rounding
                    conn.execute("INSERT INTO trips (trip_date, departure_time, regular_pax, fare_collected, expected_fare) "
                                 "VALUES ('" + r[0] + "', '" + r[1] + "', " + r[5] + ", " + r[7] + ", " + str(fare) + ")")
                    rows.append(r)
                    results.append("ok")
            except:                                                 # hides every error, even typos
                pass
    conn.commit()
    print("Done!!! Processed " + str(len(rows)) + " rows successfully 🎉")
    return True


process_data()   # runs when the file is imported, even from tests

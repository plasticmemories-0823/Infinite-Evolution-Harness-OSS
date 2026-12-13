"""Independent-by-construction version order witness, sealed off from policy learning.

Labels are authored as known rank relations over synthetic release ladders and
equivalence classes. This module does not import a candidate parser/comparator.
"""


def holdout():
    rows = []

    def order(name, versions):
        for i, left in enumerate(versions):
            for j, right in enumerate(versions):
                expected = "LT" if i < j else "GT" if i > j else "EQ"
                rows.append((f"{name}-{i}-{j}", left, right, expected))

    order("numeric-ladder", ("6.1.3", "6.1.18", "6.9.0",
                             "6.21.0", "8.0.0", "14.0.2"))
    order("release-ladder", tuple("8.4.17" + suffix for suffix in
          ("-2", "-11", "--", "-A", "-Q", "-a", "-alpha", "-alpha.2",
           "-alpha.17", "-alpha.a", "-beta", "-beta.3", "-beta.29", "-rc.4", "")))
    for base in ("7.17.0", "7.17.0-rc.11", "9.11.2-3.abc"):
        tags = ("", "+001", "+18.0", "+branch.A", "+build-7")
        for i, l in enumerate(tags):
            for j, r in enumerate(tags):
                rows.append((f"build-{base}-{i}-{j}", base+l, base+r, "EQ"))
    invalid = ("7.8", "07.8.1", "7.08.1", "7.8.01", "v7.8.1", " 7.8.1", "7.8.1\n",
               "7.8.1-00", "7.8.1-alpha.01", "7.8.1-alpha..3", "7.8.1+",
               "7.8.1+tool..next", "7.8.1+build+extra", "7.8.1-\u4e2d",
               "7.8.1-rc;next", "7.8.1+with space", "7.8.1/\x00", "7.8.1-"+"a"*128)
    for i, value in enumerate(invalid):
        rows.append((f"invalid-left-{i}", value, "7.8.1", "REJECT"))
        rows.append((f"invalid-right-{i}", "7.8.1", value, "REJECT"))
    return tuple(rows)

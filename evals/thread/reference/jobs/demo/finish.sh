#!/bin/sh
# A job ends well, another one fails.
python3 -m jobs finish 1
python3 -m jobs finish 2 --failed

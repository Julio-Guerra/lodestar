#!/bin/sh
# A failed job goes back in the queue.
python3 -m jobs retry 2

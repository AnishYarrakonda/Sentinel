# Builds the drone's firmware with our wind estimate added. This only makes a file.
# It doesn't put anything on a drone. See estimator/README.md for the steps.
#
#   make CRAZYFLIE_BASE=/path/to/crazyflie-firmware
CRAZYFLIE_BASE ?= ../../../crazyflie-firmware
OOT_CONFIG := $(PWD)/app-config
include $(CRAZYFLIE_BASE)/tools/make/oot.mk

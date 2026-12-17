TARGET := iphone:clang:latest:15.0
INSTALL_TARGET_PROCESSES = SpringBoard
ARCHS = arm64 arm64e

# Rootless（Dopamine / Taurine 等无根越狱）。
# Rootful 设备删掉这行，并把 control 里的 Architecture 改成 iphoneos-arm。
THEOS_PACKAGE_SCHEME = rootless

include $(THEOS)/makefiles/common.mk

TWEAK_NAME = HelloTweak
HelloTweak_FILES = Tweak.x
HelloTweak_CFLAGS = -fobjc-arc
HelloTweak_FRAMEWORKS = UIKit

include $(THEOS_MAKE_PATH)/tweak.mk

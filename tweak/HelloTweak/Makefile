TARGET := iphone:clang:latest:15.0
INSTALL_TARGET_PROCESSES = SpringBoard
ARCHS = arm64 arm64e

# RootHide / rootless（iphoneos-arm64，安装到 /var/jb）。
# 仓库只收 RootHide iOS 15–16 的 iphoneos-arm64 包，Rootful 包会被 build_repo.py 过滤掉。
THEOS_PACKAGE_SCHEME = rootless

include $(THEOS)/makefiles/common.mk

TWEAK_NAME = HelloTweak
HelloTweak_FILES = Tweak.x
HelloTweak_CFLAGS = -fobjc-arc
HelloTweak_FRAMEWORKS = UIKit

include $(THEOS_MAKE_PATH)/tweak.mk

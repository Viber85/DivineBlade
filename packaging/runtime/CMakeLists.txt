cmake_minimum_required(VERSION 3.20)
# Builds the pinned ps3recomp runtime the way DivineBlade ships it, and writes
# divineblade_runtime_export.cmake: the compile definitions the runtime exports
# publicly (the renderer route the boot harness compiles against). CI runs this,
# then packaging/export_runtime.py copies the result into a relocatable folder.
#
#   cmake -S packaging/runtime -B rt -G Ninja -DPS3RECOMP_DIR=<ps3recomp> -DCMAKE_BUILD_TYPE=Release
#   ninja -C rt ps3recomp_runtime ps3recomp_smoke_lift
project(DivineBladeRuntime LANGUAGES C CXX)
set(PS3RECOMP_DIR "" CACHE PATH "ps3recomp checkout at the pinned commit")
if(NOT EXISTS "${PS3RECOMP_DIR}/CMakeLists.txt")
    message(FATAL_ERROR "Set PS3RECOMP_DIR to the ps3recomp checkout")
endif()

# The portable renderer, with its Vulkan backend, and the route switch built
# with the legacy renderer on vkd3d as the fallback (the Linux build Soulbrandt
# ships). Vulkan is the route's default on Linux.
set(PS3RECOMP_RSX_HAL ON CACHE BOOL "" FORCE)
set(PS3RECOMP_RSX_D3D12_VKD3D ON CACHE BOOL "" FORCE)
set(BUILD_TESTING ON CACHE BOOL "" FORCE)   # the smoke title's targets

add_subdirectory("${PS3RECOMP_DIR}" ps3recomp)

file(GENERATE OUTPUT "${CMAKE_BINARY_DIR}/divineblade_runtime_export.cmake" CONTENT
"# Written by packaging/runtime: what a host compiling against this runtime must define.
set(DIVINEBLADE_RUNTIME_DEFS \"$<TARGET_PROPERTY:ps3recomp_runtime,INTERFACE_COMPILE_DEFINITIONS>\")
set(DIVINEBLADE_RUNTIME_DIR \"$<TARGET_FILE_DIR:ps3recomp_runtime>\")
")

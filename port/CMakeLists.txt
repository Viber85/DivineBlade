cmake_minimum_required(VERSION 3.20)
# DivineBlade: the Heavenly Sword (BCES00078 01.10) port, built against the
# pinned ps3recomp (../ps3recomp.pin). This file builds the game executable
# from three inputs:
#
#   PS3RECOMP_DIR        the ps3recomp checkout at the pinned commit
#   RECOMP_DIR           the PPU lift of the player's own EBOOT.ELF
#   SPU_DIR              the SPU lift and its workload registration (optional)
#
# and the runtime library, either prebuilt (PS3RECOMP_BUILD_DIR, as the
# AppImage ships it) or built here from PS3RECOMP_DIR (a developer checkout).
# Nothing game-derived is ever in this repository: RECOMP_DIR and SPU_DIR are
# produced on the player's machine by the launcher (launcher/divineblade).
project(DivineBlade LANGUAGES C CXX)

set(CMAKE_C_STANDARD 17)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

set(PS3RECOMP_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../ps3recomp" CACHE PATH "ps3recomp checkout (the pinned commit)")
set(RECOMP_DIR    "${CMAKE_CURRENT_SOURCE_DIR}/../work/recomp" CACHE PATH "PPU lift output")
set(SPU_DIR       "${CMAKE_CURRENT_SOURCE_DIR}/../work/spu" CACHE PATH "SPU lift output")
set(PS3RECOMP_BUILD_DIR "" CACHE PATH "Prebuilt runtime (libps3recomp_runtime.a and ps3recomp_runtime_deps.cmake); empty: build it here")
set(DIVINEBLADE_VERSION "0.0.0-dev" CACHE STRING "Launcher version, shown in the log")
option(DIVINEBLADE_SPU "Compile and register the lifted SPU images" ON)
set(DIVINEBLADE_LIFT_OPT "-O1" CACHE STRING "Optimization of the lifted PPU code (huge translation units: -O1 is the usual choice)")
option(DIVINEBLADE_SHADOW_STACK "Keep the guest shadow call stack of a --shadow-stack lift (backtraces); OFF compiles it out" ON)

foreach(dir PS3RECOMP_DIR RECOMP_DIR SPU_DIR)
    get_filename_component(${dir} "${${dir}}" ABSOLUTE)
endforeach()
message(STATUS "DivineBlade: ps3recomp ${PS3RECOMP_DIR}")
message(STATUS "DivineBlade: PPU lift  ${RECOMP_DIR}")

if(NOT EXISTS "${PS3RECOMP_DIR}/runtime/ppu/tests/boot_main.cpp")
    message(FATAL_ERROR "${PS3RECOMP_DIR} is not a ps3recomp checkout (no runtime/ppu/tests/boot_main.cpp)")
endif()
if(NOT EXISTS "${RECOMP_DIR}/ppu_recomp.h")
    message(FATAL_ERROR "No ppu_recomp.h in ${RECOMP_DIR}: lift the game first (divineblade lift)")
endif()

# --- The runtime library -----------------------------------------------------
if(PS3RECOMP_BUILD_DIR)
    get_filename_component(PS3RECOMP_BUILD_DIR "${PS3RECOMP_BUILD_DIR}" ABSOLUTE)
    set(_rt "${PS3RECOMP_BUILD_DIR}/libps3recomp_runtime.a")
    if(NOT EXISTS "${_rt}")
        message(FATAL_ERROR "No prebuilt runtime at ${_rt}")
    endif()
    add_library(ps3recomp_runtime STATIC IMPORTED GLOBAL)
    set_target_properties(ps3recomp_runtime PROPERTIES IMPORTED_LOCATION "${_rt}")
    # The static libraries the runtime links (SDL3, glslang, SPIRV-Tools, ...),
    # listed by ps3recomp's configure beside the library.
    set(_deps "${PS3RECOMP_BUILD_DIR}/ps3recomp_runtime_deps.cmake")
    if(EXISTS "${_deps}")
        set(PS3RECOMP_RUNTIME_DEPS "")
        include("${_deps}")
        set_property(TARGET ps3recomp_runtime APPEND PROPERTY INTERFACE_LINK_LIBRARIES ${PS3RECOMP_RUNTIME_DEPS})
    endif()
    # Compile definitions the runtime exports publicly (the renderer route the
    # boot harness compiles against) and the shared libraries it links (vkd3d),
    # written by packaging/export_runtime.py. Without the file: a runtime built
    # with neither (the null backend alone).
    set(_defs "${PS3RECOMP_BUILD_DIR}/divineblade_runtime_defs.cmake")
    if(EXISTS "${_defs}")
        set(DIVINEBLADE_RUNTIME_DEFS "")
        set(DIVINEBLADE_RUNTIME_SHARED "")
        include("${_defs}")
        set_property(TARGET ps3recomp_runtime APPEND PROPERTY INTERFACE_COMPILE_DEFINITIONS ${DIVINEBLADE_RUNTIME_DEFS})
        set_property(TARGET ps3recomp_runtime APPEND PROPERTY INTERFACE_LINK_LIBRARIES ${DIVINEBLADE_RUNTIME_SHARED})
        message(STATUS "DivineBlade: runtime defines ${DIVINEBLADE_RUNTIME_DEFS}")
    endif()
    find_package(Threads REQUIRED)
    set_property(TARGET ps3recomp_runtime APPEND PROPERTY INTERFACE_LINK_LIBRARIES Threads::Threads ${CMAKE_DL_LIBS} m)
    message(STATUS "DivineBlade: prebuilt runtime ${_rt}")
else()
    add_subdirectory("${PS3RECOMP_DIR}" "${CMAKE_BINARY_DIR}/ps3recomp" EXCLUDE_FROM_ALL)
    message(STATUS "DivineBlade: runtime built from source")
endif()

# --- The PPU lift ------------------------------------------------------------
file(GLOB RECOMP_SOURCES CONFIGURE_DEPENDS "${RECOMP_DIR}/*.c" "${RECOMP_DIR}/*.cpp")
list(FILTER RECOMP_SOURCES EXCLUDE REGEX "/(hle_nid_table|ppu_hle_nids)\\.cpp$")
if(NOT RECOMP_SOURCES)
    message(FATAL_ERROR "${RECOMP_DIR} has ppu_recomp.h but no lifted sources")
endif()
list(LENGTH RECOMP_SOURCES _n)
message(STATUS "DivineBlade: ${_n} lifted PPU source file(s)")

# The HLE NID table: the lift's own if it has one, otherwise generated from the
# runtime's modules (the canonical every-module table).
if(EXISTS "${RECOMP_DIR}/hle_nid_table.cpp")
    set(HLE_NID_TABLE "${RECOMP_DIR}/hle_nid_table.cpp")
else()
    find_package(Python3 COMPONENTS Interpreter REQUIRED)
    set(HLE_NID_TABLE "${CMAKE_CURRENT_BINARY_DIR}/hle_nid_table.cpp")
    add_custom_command(OUTPUT "${HLE_NID_TABLE}"
        COMMAND "${Python3_EXECUTABLE}" "${PS3RECOMP_DIR}/tools/gen_hle_nids.py" --all --out "${HLE_NID_TABLE}"
        DEPENDS "${PS3RECOMP_DIR}/tools/gen_hle_nids.py"
        COMMENT "Generating the HLE NID table")
endif()

# --- The SPU lift (optional) -------------------------------------------------
set(SPU_SOURCES "")
if(DIVINEBLADE_SPU)
    file(GLOB _spu CONFIGURE_DEPENDS "${SPU_DIR}/*/spu_recomp.c")
    if(_spu)
        # Reuse the local policy lift; compile a build-directory overlay of
        # only this one image. Its local header remains in the original dir.
        set(_hs_policy "${SPU_DIR}/jobmanager_policy/spu_recomp.c")
        if(EXISTS "${_hs_policy}")
            find_package(Python3 COMPONENTS Interpreter REQUIRED)
            set(_hs_policy_copy "${CMAKE_BINARY_DIR}/hs_policy/spu_recomp.c")
            execute_process(
                COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/hs_wws_trace_overlay.py"
                        "${_hs_policy}" "${_hs_policy_copy}"
                RESULT_VARIABLE _hs_policy_rc)
            if(NOT _hs_policy_rc EQUAL 0)
                message(FATAL_ERROR "HS policy trace overlay generation failed")
            endif()
            set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
                "${_hs_policy}" "${CMAKE_CURRENT_SOURCE_DIR}/hs_wws_trace_overlay.py")
            list(REMOVE_ITEM _spu "${_hs_policy}")
            list(APPEND _spu "${_hs_policy_copy}")
        endif()
        list(APPEND SPU_SOURCES ${_spu} "${PS3RECOMP_DIR}/runtime/spu/spu_dispatch_mt.c")
        if(EXISTS "${SPU_DIR}/spu_workloads.c")
            list(APPEND SPU_SOURCES "${SPU_DIR}/spu_workloads.c")
        endif()
        list(LENGTH _spu _n)
        message(STATUS "DivineBlade: ${_n} lifted SPU image(s)")
        set_source_files_properties(${SPU_SOURCES} PROPERTIES
            INCLUDE_DIRECTORIES "${PS3RECOMP_DIR}/runtime/spu"
            COMPILE_DEFINITIONS SPU_USE_DISPATCH_MT
            COMPILE_OPTIONS "-O2;-w")
        if(DEFINED _hs_policy_copy)
            set_property(SOURCE "${_hs_policy_copy}" APPEND PROPERTY
                INCLUDE_DIRECTORIES "${SPU_DIR}/jobmanager_policy")
        endif()
    else()
        message(STATUS "DivineBlade: no SPU lift in ${SPU_DIR}")
    endif()
endif()

# --- Heavenly Sword memory compatibility (port-only overlay) ----------------
# Generate the two replacement sources without changing the shipped SDK or its
# static archive. Providing every symbol from sys_memory.c directly prevents
# the archive's original sys_memory object from being extracted by the linker.
find_package(Python3 COMPONENTS Interpreter REQUIRED)
set(_hs_memory_dir "${CMAKE_BINARY_DIR}/hs_memory_overlay")
execute_process(
    COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/hs_memory_overlay.py"
            "${PS3RECOMP_DIR}" "${_hs_memory_dir}"
    RESULT_VARIABLE _hs_memory_rc)
if(NOT _hs_memory_rc EQUAL 0)
    message(FATAL_ERROR "Heavenly Sword memory overlay did not match the pinned ps3recomp")
endif()
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
    "${CMAKE_CURRENT_SOURCE_DIR}/hs_memory_overlay.py"
    "${PS3RECOMP_DIR}/runtime/syscalls/sys_memory.c"
    "${PS3RECOMP_DIR}/runtime/ppu/ppu_loader.cpp")

# --- Heavenly Sword WWS policy compatibility --------------------------------
set(_hs_spu_dir "${CMAKE_BINARY_DIR}/hs_spu_overlay")
execute_process(
    COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/hs_spu_overlay.py"
            "${PS3RECOMP_DIR}" "${_hs_spu_dir}"
    RESULT_VARIABLE _hs_spu_rc)
if(NOT _hs_spu_rc EQUAL 0)
    message(FATAL_ERROR "Heavenly Sword SPU overlay did not match the pinned ps3recomp")
endif()
set(_hs_spu_sources "${_hs_spu_dir}/spu_channels.c" "${_hs_spu_dir}/spu_interp.c")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
    "${CMAKE_CURRENT_SOURCE_DIR}/hs_spu_overlay.py"
    "${PS3RECOMP_DIR}/runtime/spu/spu_channels.c"
    "${PS3RECOMP_DIR}/runtime/spu/spu_interp.c")
if(NOT WIN32)
    set_source_files_properties(${_hs_spu_sources} PROPERTIES COMPILE_DEFINITIONS "_GNU_SOURCE")
endif()
if(CMAKE_C_COMPILER_ID MATCHES "Clang|GNU")
    set_property(SOURCE ${_hs_spu_sources} APPEND PROPERTY COMPILE_OPTIONS -O2 -ffp-contract=off -fno-strict-aliasing)
    include(CheckCCompilerFlag)
    check_c_compiler_flag(-msse4.1 DB_HAS_MSSE41)
    if(DB_HAS_MSSE41)
        set_property(SOURCE ${_hs_spu_sources} APPEND PROPERTY COMPILE_OPTIONS -msse4.1)
    endif()
endif()

# --- The executable ----------------------------------------------------------
add_executable(divineblade
    ${RECOMP_SOURCES}
    ${SPU_SOURCES}
    ${_hs_spu_sources}
    "${HLE_NID_TABLE}"
    "${_hs_memory_dir}/ppu_loader.cpp"
    "${_hs_memory_dir}/sys_memory.c"
    "${PS3RECOMP_DIR}/runtime/ppu/ppu_hle.cpp"
    "${PS3RECOMP_DIR}/runtime/ppu/ppu_fs.cpp"
    "${PS3RECOMP_DIR}/runtime/ppu/ppu_sysprx.cpp"
    "${PS3RECOMP_DIR}/runtime/ppu/tests/boot_main.cpp"   # the toolkit's instrumented boot harness
    hs_port.cpp
)
# The lift's fixed header with one addition to the shadow stack's frame guard: while a thread's g_ds_cov is set,
# every lifted call on that thread also records its caller -> callee edge (hs_port.cpp, DIVINEBLADE_PROFILE).
# One thread-local load per call otherwise. Taken from the pinned ps3recomp at configure time; if the guard's text
# is not the expected one, the header is used unchanged and the edge recording reads as empty.
set(_lift_h "${PS3RECOMP_DIR}/include/ps3emu/ppu_lift.h")
file(READ "${_lift_h}" _lift)
set(_guard "struct DsFrame { DsFrame(unsigned a){ if (g_ds_sp < 8192u) g_ds_stk[g_ds_sp] = a; ++g_ds_sp; }")
string(FIND "${_lift}" "${_guard}" _at)
if(_at GREATER -1)
    string(REPLACE "${_guard}"
        "extern \"C\" { extern DS_TLS unsigned char g_ds_cov; void ds_cov_hit(unsigned callee); }\nstruct DsFrame { DsFrame(unsigned a){ if (__builtin_expect(g_ds_cov, 0)) ds_cov_hit(a); if (g_ds_sp < 8192u) g_ds_stk[g_ds_sp] = a; ++g_ds_sp; }"
        _lift "${_lift}")
    set(_override "${CMAKE_BINARY_DIR}/lift_override")
    file(MAKE_DIRECTORY "${_override}/ps3emu")
    file(CONFIGURE OUTPUT "${_override}/ps3emu/ppu_lift.h" CONTENT "${_lift}" @ONLY)
    target_include_directories(divineblade BEFORE PRIVATE "${_override}")
    message(STATUS "DivineBlade: call-edge recording in the shadow stack's frame guard")
else()
    message(WARNING "DivineBlade: ppu_lift.h's frame guard changed; no call-edge recording")
endif()
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${_lift_h}")

target_include_directories(divineblade PRIVATE
    "${RECOMP_DIR}"
    "${PS3RECOMP_DIR}/include"
    "${PS3RECOMP_DIR}/runtime/ppu"
    "${PS3RECOMP_DIR}/runtime/spu"
    "${PS3RECOMP_DIR}/runtime/memory"
    "${PS3RECOMP_DIR}/runtime/syscalls"
    "${PS3RECOMP_DIR}/runtime/platform"
    "${PS3RECOMP_DIR}/libs/video"
    "${CMAKE_CURRENT_SOURCE_DIR}"
)
# Only the file that prints it: as a target-wide definition the version was on every lifted file's command line,
# and each release recompiled the whole game.
set_source_files_properties(hs_port.cpp PROPERTIES COMPILE_DEFINITIONS "DIVINEBLADE_VERSION=\"${DIVINEBLADE_VERSION}\"")
target_link_libraries(divineblade PRIVATE ps3recomp_runtime)
set_target_properties(divineblade PROPERTIES LINKER_LANGUAGE CXX)

if(CMAKE_CXX_COMPILER_ID MATCHES "Clang|GNU")
    target_compile_options(divineblade PRIVATE -Wall -Wno-unused-parameter -fno-strict-aliasing)
endif()
# Lifted code: machine-generated, so no warnings; and no floating-point
# contraction, so a PPC fmadd stays the one rounding it is and nothing else
# becomes one.
set_source_files_properties(${RECOMP_SOURCES} PROPERTIES COMPILE_OPTIONS "-w;-ffp-contract=off;${DIVINEBLADE_LIFT_OPT}")
if(NOT DIVINEBLADE_SHADOW_STACK)
    target_compile_definitions(divineblade PRIVATE DS_NO_SHADOW_STACK)
endif()

# vkd3d and other shared libraries shipped beside the executable.
if(UNIX AND NOT APPLE)
    set_target_properties(divineblade PROPERTIES BUILD_RPATH "\$ORIGIN;\$ORIGIN/lib" INSTALL_RPATH "\$ORIGIN;\$ORIGIN/lib")
endif()

install(TARGETS divineblade RUNTIME DESTINATION bin)

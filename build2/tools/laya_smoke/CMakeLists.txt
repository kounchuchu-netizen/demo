project(stage4-next-word-probe CXX)

add_executable(stage4-debug-capture ../../../../tests/debug_capture.cpp)

add_executable(stage4-next-word-probe ../../../../tests/laya_runtime_probe.cpp)
target_include_directories(stage4-next-word-probe PRIVATE
    ${CMAKE_SOURCE_DIR}/engine/src/laya
)
target_link_libraries(stage4-next-word-probe PRIVATE cxxime-engine nlohmann_json)
if(LAYA_ORT_RUNTIME_FILES)
    add_custom_command(TARGET stage4-next-word-probe POST_BUILD
        COMMAND ${CMAKE_COMMAND} -E copy_if_different ${LAYA_ORT_RUNTIME_FILES}
                $<TARGET_FILE_DIR:stage4-next-word-probe>)
endif()

proc generate {} {
    set appdir [file normalize [file join [file dirname [info script]] ..]]
    setws [file dirname $appdir]
    platform active system_top
    domain active standalone_ps7_cortexa9_0
    bsp setlib -name lwip211 -ver 1.8
    bsp config api_mode RAW_API
    bsp config lwip_dhcp false
    bsp config phy_link_speed CONFIG_LINKSPEED_AUTODETECT
    # Keep MSS=1460/MTU=1500. A larger send queue and pbuf reference pool are
    # required by the continuous, no-copy data port (5002).
    bsp config tcp_snd_buf 65535
    bsp config tcp_wnd 65535
    bsp config mem_size 2097152
    bsp config memp_n_pbuf 1024
    bsp config memp_n_tcp_seg 1024
    bsp config pbuf_pool_size 512
    bsp config n_tx_descriptors 256
    bsp config n_rx_descriptors 256
    platform generate
    puts SDR_PLATFORM_GENERATED
}
if {[catch {generate} message]} {
    puts stderr $::errorInfo
    exit 1
}
exit 0

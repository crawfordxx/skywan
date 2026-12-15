fn main() {
    std::process::exit(skywan_client_core::runner::main(
        skywan_windows::CLIENT_NAME,
        skywan_windows::real_backends,
    ));
}

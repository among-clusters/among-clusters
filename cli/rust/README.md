# amongctl native owner CLI

The maintained runtime is this Rust binary. Python files beside this directory
remain reference and acceptance tools; they are not required to run the binary.
The binary calls the customer's installed `kubectl`, preserving explicit
kubeconfig/context and RBAC. It does not copy or embed credentials.

```sh
cd cli/rust
cargo fmt --check
cargo test --locked
cargo build --release --locked
install -m 700 target/release/amongctl "$HOME/.local/bin/amongctl"
```

Cargo.lock pins dependencies. Candidate acceptance currently covers Linux amd64
on Ubuntu 26.04 using Rust 1.93.1; the binary is dynamically linked to glibc.
A binary built on that host is not a claim of compatibility with older Linux,
macOS, Windows, or ARM. Build from source for the customer's platform; a static
multi-platform release is not yet supplied. `kubectl` remains an external runtime
dependency. No runtime or chart version is published by this change.

Errors classify failed kubectl operations without echoing credential-plugin
stderr. Use the customer's own kubectl diagnostics to investigate connectivity
or RBAC failures. Receipts are atomically replaced with private mode 0600;
receipt symlinks are rejected. Functional convergence still needs actual traffic
verification after every accepted configuration edit.

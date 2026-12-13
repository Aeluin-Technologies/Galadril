pub fn required(value: Option<i32>) -> i32 {
    value.unwrap()
}

pub fn checked(value: Option<i32>) -> Result<i32, &'static str> {
    value.ok_or("value is required")
}

pub unsafe trait ValidatedBuffer {}

#[allow(dead_code)]
pub fn first(values: &[u64]) -> u8 {
    values[0] as u8
}

pub fn unbounded() -> std::sync::mpsc::Sender<u8> {
    std::sync::mpsc::channel().0
}

pub fn leaked(value: String) {
    std::mem::forget(value);
}

#[expect(
    dead_code,
    reason = "This public function deliberately has no dead code diagnostic"
)]
pub fn obsolete_exception() {}

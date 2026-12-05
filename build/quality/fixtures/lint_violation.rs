pub fn required(value: Option<i32>) -> i32 {
    value.unwrap()
}

pub fn checked(value: Option<i32>) -> Result<i32, &'static str> {
    value.ok_or("value is required")
}

pub unsafe trait ValidatedBuffer {}

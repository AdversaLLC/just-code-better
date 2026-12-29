//! A tiny Rust original for just-code-better's Rust adapter.

pub fn clip(x: i64, lo: i64, hi: i64) -> i64 {
    if lo > hi {
        panic!("lo > hi")
    }
    if x < lo { lo } else if x > hi { hi } else { x }
}

pub fn mean(xs: Vec<f64>) -> f64 {
    if xs.is_empty() {
        panic!("empty")
    }
    let mut s = 0.0;
    for x in &xs {
        s += x;
    }
    s / xs.len() as f64
}

pub fn greet(name: String) -> String {
    format!("hello, {}!", name)
}

pub fn parse_even(n: i64) -> Result<i64, String> {
    if n % 2 == 0 { Ok(n / 2) } else { Err(format!("odd: {}", n)) }
}

pub fn first_or(xs: Vec<i64>, d: i64) -> i64 {
    xs.first().copied().unwrap_or(d)
}

pub fn maybe_len(s: Option<String>) -> i64 {
    match s {
        None => -1,
        Some(x) => x.len() as i64,
    }
}

pub fn doubled(xs: Vec<i64>) -> Vec<i64> {
    xs.into_iter().map(|x| x.wrapping_mul(2)).collect()
}

fn private_helper(x: i64) -> i64 {
    x + 1
}

pub fn log_it(x: i64) -> i64 {
    println!("x = {}", x);
    x
}

pub fn swap_sign(x: &mut i64) {
    *x = -*x;
}

pub fn vec_add(a: [f64; 3], b: [f64; 3]) -> [f64; 3] {
    [a[0] + b[0], a[1] + b[1], a[2] + b[2]]
}

pub fn push_evens(out: &mut Vec<i64>, xs: Vec<i64>) {
    for x in xs {
        if x % 2 == 0 {
            out.push(x);
        }
    }
}

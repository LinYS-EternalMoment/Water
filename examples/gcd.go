func gcd(a, b) {
    for b != 0 {
        let t = b;
        b = a % b;
        a = t;
    }
    return a;
}
fmt.Println(gcd(48, 18));

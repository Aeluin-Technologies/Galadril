//! Streaming fixed-depth enumeration. Only the current prefix is retained.

pub(crate) fn visit<T: Copy, E>(
    mut input: &[T],
    remaining: usize,
    prefix: &mut Vec<T>,
    consumer: &mut impl FnMut(&[T]) -> Result<(), E>,
) -> Result<(), E> {
    if remaining == 0 {
        return consumer(prefix);
    }
    while input.len() >= remaining {
        let Some((&first, rest)) = input.split_first() else {
            break;
        };
        prefix.push(first);
        let result = visit(rest, remaining - 1, prefix, consumer);
        prefix.pop();
        result?;
        input = rest;
    }
    Ok(())
}
#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn each_subset_once_at_its_depth() -> Result<(), ()> {
        for size in 0..=10 {
            let input: Vec<_> = (0..size).collect();
            for depth in 0..=size + 1 {
                let mut actual = Vec::new();
                visit(&input, depth, &mut Vec::new(), &mut |set| {
                    actual.push(set.to_vec());
                    Ok(())
                })?;
                let mut expected = Vec::new();
                for mask in 0_u32..(1 << size) {
                    if usize::try_from(mask.count_ones()) == Ok(depth) {
                        expected.push(
                            input
                                .iter()
                                .copied()
                                .filter(|i| mask & (1 << i) != 0)
                                .collect::<Vec<_>>(),
                        );
                    }
                }
                expected.sort_unstable();
                assert_eq!(actual, expected);
            }
        }
        Ok(())
    }
}

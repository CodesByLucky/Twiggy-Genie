// Cult UI rolling-number (MIT): https://www.cult-ui.com/r/rolling-number.json
'use client';

import { useEffect } from 'react';
import { motion, MotionValue, useSpring, useTransform, useReducedMotion } from 'motion/react';

interface RollingNumberProps {
  disabled?: boolean;
  value: number;
  mass?: number;
  stiffness?: number;
  damping?: number;
  precision?: number;
  format?: (value: number) => string;
  onAnimationStart?: () => void;
  onAnimationComplete?: () => void;
}

export function RollingNumber({
  value,
  disabled = false,
  mass = 0.8,
  stiffness = 75,
  damping = 15,
  precision = 0,
  format = (num) => num.toLocaleString(),
  onAnimationStart,
  onAnimationComplete,
}: RollingNumberProps) {
  const reducedMotion = useReducedMotion();
  const spring = useSpring(value, { mass, stiffness, damping });
  const display: MotionValue<string> = useTransform(spring, (current) =>
    format(parseFloat(current.toFixed(precision))),
  );

  useEffect(() => {
    if (reducedMotion || disabled) spring.jump(value);
    else spring.set(value);
    if (onAnimationStart) onAnimationStart();
    const unsubscribe = spring.on('change', () => {
      if (spring.get() === value && onAnimationComplete) onAnimationComplete();
    });
    return () => unsubscribe();
  }, [spring, value, reducedMotion, disabled, onAnimationStart, onAnimationComplete]);

  return <motion.span>{display}</motion.span>;
}
